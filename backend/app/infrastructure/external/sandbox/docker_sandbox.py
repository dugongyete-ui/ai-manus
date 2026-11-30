from typing import Dict, Any, Optional, List, BinaryIO
import uuid
import httpx
import docker
import socket
import logging
import asyncio
import io
from async_lru import alru_cache
from app.core.config import get_settings
from app.domain.models.tool_result import ToolResult
from app.domain.external.sandbox import Sandbox, SandboxUnavailableError
from app.infrastructure.external.browser.browser_use_browser import BrowserUseBrowser
from app.infrastructure.external.browser.playwright_browser import PlaywrightBrowser
from app.domain.external.browser import Browser

logger = logging.getLogger(__name__)

# Sentinel: omit max_length from the request so sandbox applies its agent-facing default.
_UNSET = object()


class DockerSandbox(Sandbox):
    def __init__(self, ip: str = None, container_name: str = None):
        """Initialize Docker sandbox and API interaction client

        ``ip`` may be either a plain host/IP (legacy Docker mode, the sandbox
        HTTP API is assumed on port 8080) or a full http(s) URL (remote
        gateway mode, e.g. instabox TLS tunnels).
        """
        settings = get_settings()
        # Long read timeout for long-running shell waits, but a short connect
        # timeout so an unreachable gateway fails fast instead of hanging.
        self.client = httpx.AsyncClient(timeout=httpx.Timeout(300.0, connect=10.0))
        # Separate short-timeout client for readiness probes — never block a
        # reconnect on a slow main request.
        self._probe_client = httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=5.0))
        self._ready = False
        self._ready_lock = asyncio.Lock()
        self.ip = ip
        if self.ip and self.ip.startswith(("http://", "https://")):
            self.base_url = self.ip.rstrip("/")
            self._is_remote_gateway = True
        else:
            self.base_url = f"http://{self.ip}:8080" if self.ip else None
            self._is_remote_gateway = False
        self._vnc_url = settings.sandbox_vnc_url or (
            f"ws://{self.ip}:5901" if self.ip else ""
        )
        self._cdp_url = settings.sandbox_cdp_url or (
            f"http://{self.ip}:9222" if self.ip else ""
        )
        self._container_name = container_name
    
    @property
    def id(self) -> str:
        """Sandbox ID"""
        if not self._container_name:
            return "dev-sandbox"
        return self._container_name
    
    
    @property
    def cdp_url(self) -> str:
        return self._cdp_url

    @property
    def vnc_url(self) -> str:
        return self._vnc_url

    @staticmethod
    def _get_container_ip(container) -> str:
        """Get container IP address from network settings
        
        Args:
            container: Docker container instance
            
        Returns:
            Container IP address
        """
        # Get container network settings
        network_settings = container.attrs['NetworkSettings']

        # Use .get() to avoid KeyError on newer Docker versions (e.g. Debian 13)
        # where the top-level IPAddress field may be absent when the container
        # is attached to a user-defined network instead of the default bridge.
        ip_address = network_settings.get('IPAddress', '')

        # Fall back to per-network IP when the top-level field is empty
        if not ip_address:
            networks = network_settings.get('Networks', {})
            for network_config in networks.values():
                candidate = network_config.get('IPAddress', '')
                if candidate:
                    ip_address = candidate
                    break

        return ip_address

    @staticmethod
    def _create_task() -> 'DockerSandbox':
        """Create a new Docker sandbox (static method)
        
        Args:
            image: Docker image name
            name_prefix: Container name prefix
            
        Returns:
            DockerSandbox instance
        """
        # Use configured default values
        settings = get_settings()

        image = settings.sandbox_image
        name_prefix = settings.sandbox_name_prefix
        container_name = f"{name_prefix}-{str(uuid.uuid4())[:8]}"
        
        try:
            # Create Docker client
            docker_client = docker.from_env()

            # Prepare container configuration
            container_config = {
                "image": image,
                "name": container_name,
                "detach": True,
                "remove": True,
                "environment": {
                    "SERVICE_TIMEOUT_MINUTES": settings.sandbox_ttl_minutes,
                    "CHROME_ARGS": settings.sandbox_chrome_args,
                    "HTTPS_PROXY": settings.sandbox_https_proxy,
                    "HTTP_PROXY": settings.sandbox_http_proxy,
                    "NO_PROXY": settings.sandbox_no_proxy
                }
            }
            
            # Add network to container config if configured
            if settings.sandbox_network:
                container_config["network"] = settings.sandbox_network
            
            # Create container
            container = docker_client.containers.run(**container_config)
            
            # Get container IP address
            container.reload()  # Refresh container info
            ip_address = DockerSandbox._get_container_ip(container)
            
            # Create and return DockerSandbox instance
            return DockerSandbox(
                ip=ip_address,
                container_name=container_name
            )
            
        except Exception as e:
            raise Exception(f"Failed to create Docker sandbox: {str(e)}")

    async def ensure_ready(self) -> None:
        """Fast idempotent readiness gate (see Sandbox protocol).

        Success is cached so subsequent calls in the same process are
        zero-cost. Raises :class:`SandboxUnavailableError` when the machine
        stays unreachable beyond its probe budget.
        """
        if self._ready:
            return
        async with self._ready_lock:
            if self._ready:
                return
            await self.ensure_sandbox()
            self._ready = True

    async def ensure_sandbox(self) -> None:
        """Ensure sandbox services are ready; raise SandboxUnavailableError when unreachable.

        Previously this looped 30x2s silently and never raised, so a dead
        gateway cost 60s per task and failures surfaced much later as opaque
        tool errors. It now has a bounded probe budget and reports honestly.
        """
        # Remote gateway mode: make sure the persistent home is reachable at
        # the canonical /home/ubuntu path (rootfs resets on machine reboot).
        if self._is_remote_gateway:
            try:
                await self._probe_client.post(
                    f"{self.base_url}/api/v1/shell/exec",
                    json={
                        "id": f"init-{uuid.uuid4().hex[:8]}",
                        "exec_dir": "/tmp",
                        "command": (
                            "sudo -n ln -sfn /data/home /home/ubuntu 2>/dev/null; "
                            "sudo -n mkdir -p /home/ubuntu/upload /home/ubuntu/tmp 2>/dev/null; echo ok"
                        ),
                    },
                )
            except Exception as e:
                logger.warning("Remote sandbox init step failed: %s", e)

        max_retries = 15  # Probe attempts (~30s worst case per ensure cycle)
        retry_interval = 2  # Seconds between retries
        last_error = "unreachable"

        for attempt in range(max_retries):
            try:
                response = await self._probe_client.get(f"{self.base_url}/api/v1/supervisor/status")

                # Remote gateways (e.g. instabox) may run an older sandbox
                # service without the supervisor status route. The sandbox
                # itself is already up in that deployment — treat 404 as
                # "sandbox ready" and continue immediately.
                if response.status_code == 404:
                    logger.info(
                        "Supervisor status endpoint unavailable (%s) — "
                        "treating remote sandbox as ready",
                        self.base_url,
                    )
                    return

                response.raise_for_status()

                # Parse response as ToolResult
                tool_result = ToolResult(**response.json())

                if not tool_result.success:
                    last_error = tool_result.message or "supervisor check failed"
                    logger.warning(f"Supervisor status check failed: {last_error}")
                    await asyncio.sleep(retry_interval)
                    continue

                services = tool_result.data or []
                if not services:
                    last_error = "no services in supervisor status"
                    logger.warning("No services found in supervisor status")
                    await asyncio.sleep(retry_interval)
                    continue

                # Check if all services are RUNNING
                # socat (public CDP forwarder 9222->8222) is optional: the
                # instabox-local backend talks to Chrome directly on 8222, so
                # it may be intentionally stopped.
                all_running = True
                non_running_services = []

                for service in services:
                    service_name = service.get("name", "unknown")
                    state_name = service.get("statename", "")
                    if service_name == "socat":
                        continue

                    if state_name != "RUNNING":
                        all_running = False
                        non_running_services.append(f"{service_name}({state_name})")

                if all_running:
                    logger.info(f"All {len(services)} services are RUNNING - sandbox is ready")
                    return  # Success - all services are running

                last_error = f"services not running: {', '.join(non_running_services)}"
                logger.info(
                    "Waiting for services to start... Non-running: %s (attempt %s/%s)",
                    ", ".join(non_running_services),
                    attempt + 1,
                    max_retries,
                )
                await asyncio.sleep(retry_interval)

            except Exception as e:
                last_error = str(e)
                logger.warning(
                    "Failed to check supervisor status (attempt %s/%s): %s",
                    attempt + 1,
                    max_retries,
                    last_error,
                )
                await asyncio.sleep(retry_interval)

        # Bounded retries exhausted — report honestly so callers can retry
        # with backoff / inform the user instead of failing opaquely later.
        error_message = (
            f"Sandbox services not ready after {max_retries} probe attempts: {last_error}"
        )
        logger.error("Sandbox %s unavailable: %s", self.base_url, error_message)
        raise SandboxUnavailableError(error_message)

    async def _request(self, method: str, path: str, **kwargs) -> httpx.Response:
        """HTTP request with transparent reconnect when the gateway blips.

        A dropped connection (InstaBox restart, network flap) marks the
        sandbox not-ready, re-establishes readiness once, then retries the
        request — so mid-task outages recover without failing the step.
        ``path`` accepts either a plain path (``/api/v1/...``, prepended with
        the base URL) or an absolute URL (used as-is).
        """
        url = path if path.startswith(("http://", "https://")) else f"{self.base_url}{path}"
        try:
            return await self.client.request(method, url, **kwargs)
        except httpx.TransportError as transport_error:
            self._ready = False
            logger.warning(
                "Sandbox %s connection lost (%s) — reconnecting before retry",
                self.base_url,
                transport_error,
            )
            try:
                await asyncio.wait_for(self.ensure_ready(), timeout=60)
            except (SandboxUnavailableError, asyncio.TimeoutError) as e:
                raise SandboxUnavailableError(
                    f"Sandbox at {self.base_url} is unreachable: {e}"
                ) from transport_error
            return await self.client.request(method, url, **kwargs)

    async def exec_command(self, session_id: str, exec_dir: str, command: str) -> ToolResult:
        response = await self._request(
            "POST", f"{self.base_url}/api/v1/shell/exec",
            json={
                "id": session_id,
                "exec_dir": exec_dir,
                "command": command
            }
        )
        return ToolResult(**response.json())

    async def view_shell(self, session_id: str, console: bool = False) -> ToolResult:
        response = await self._request(
            "POST", f"{self.base_url}/api/v1/shell/view",
            json={
                "id": session_id,
                "console": console
            }
        )
        return ToolResult(**response.json())

    async def wait_for_process(self, session_id: str, seconds: Optional[int] = None) -> ToolResult:
        response = await self._request(
            "POST", f"{self.base_url}/api/v1/shell/wait",
            json={
                "id": session_id,
                "seconds": seconds
            }
        )
        return ToolResult(**response.json())

    async def write_to_process(self, session_id: str, input_text: str, press_enter: bool = True) -> ToolResult:
        response = await self._request(
            "POST", f"{self.base_url}/api/v1/shell/write",
            json={
                "id": session_id,
                "input": input_text,
                "press_enter": press_enter
            }
        )
        return ToolResult(**response.json())

    async def kill_process(self, session_id: str) -> ToolResult:
        response = await self._request(
            "POST", f"{self.base_url}/api/v1/shell/kill",
            json={"id": session_id}
        )
        return ToolResult(**response.json())

    async def file_write(self, file: str, content: str, append: bool = False, 
                        leading_newline: bool = False, trailing_newline: bool = False, 
                        sudo: bool = False) -> ToolResult:
        """Write content to file
        
        Args:
            file: File path
            content: Content to write
            append: Whether to append content
            leading_newline: Whether to add newline before content
            trailing_newline: Whether to add newline after content
            sudo: Whether to use sudo privileges
            
        Returns:
            Result of write operation
        """
        response = await self._request(
            "POST", f"{self.base_url}/api/v1/file/write",
            json={
                "file": file,
                "content": content,
                "append": append,
                "leading_newline": leading_newline,
                "trailing_newline": trailing_newline,
                "sudo": sudo
            }
        )
        return ToolResult(**response.json())

    async def file_read(
        self,
        file: str,
        start_line: int = None,
        end_line: int = None,
        sudo: bool = False,
        max_length=_UNSET,
    ) -> ToolResult:
        """Read file content
        
        Args:
            file: File path
            start_line: Start line number
            end_line: End line number
            sudo: Whether to use sudo privileges
            max_length: Omit for sandbox default (agent-safe cap). Pass None for full content
                (UI / diffs). Pass an int to set an explicit cap.
            
        Returns:
            File content
        """
        payload = {
            "file": file,
            "start_line": start_line,
            "end_line": end_line,
            "sudo": sudo,
        }
        if max_length is not _UNSET:
            payload["max_length"] = max_length
        response = await self._request(
            "POST", f"{self.base_url}/api/v1/file/read",
            json=payload,
        )
        return ToolResult(**response.json())
        
    async def file_exists(self, path: str) -> ToolResult:
        """Check if file exists
        
        Args:
            path: File path
            
        Returns:
            Whether file exists
        """
        response = await self._request(
            "POST", f"{self.base_url}/api/v1/file/exists",
            json={"path": path}
        )
        return ToolResult(**response.json())
        
    async def file_delete(self, path: str) -> ToolResult:
        """Delete file
        
        Args:
            path: File path
            
        Returns:
            Result of delete operation
        """
        response = await self._request(
            "POST", f"{self.base_url}/api/v1/file/delete",
            json={"path": path}
        )
        return ToolResult(**response.json())
        
    async def file_list(self, path: str) -> ToolResult:
        """List directory contents
        
        Args:
            path: Directory path
            
        Returns:
            List of directory contents
        """
        response = await self._request(
            "POST", f"{self.base_url}/api/v1/file/list",
            json={"path": path}
        )
        return ToolResult(**response.json())

    async def file_replace(self, file: str, old_str: str, new_str: str, sudo: bool = False) -> ToolResult:
        """Replace string in file
        
        Args:
            file: File path
            old_str: String to replace
            new_str: String to replace with
            sudo: Whether to use sudo privileges
            
        Returns:
            Result of replace operation
        """
        response = await self._request(
            "POST", f"{self.base_url}/api/v1/file/replace",
            json={
                "file": file,
                "old_str": old_str,
                "new_str": new_str,
                "sudo": sudo
            }
        )
        return ToolResult(**response.json())

    async def file_search(self, file: str, regex: str, sudo: bool = False) -> ToolResult:
        """Search in file content
        
        Args:
            file: File path
            regex: Regular expression
            sudo: Whether to use sudo privileges
            
        Returns:
            Search results
        """
        response = await self._request(
            "POST", f"{self.base_url}/api/v1/file/search",
            json={
                "file": file,
                "regex": regex,
                "sudo": sudo
            }
        )
        return ToolResult(**response.json())

    async def file_find(self, path: str, glob_pattern: str) -> ToolResult:
        """Find files by name pattern
        
        Args:
            path: Search directory path
            glob_pattern: Glob match pattern
            
        Returns:
            List of found files
        """
        response = await self._request(
            "POST", f"{self.base_url}/api/v1/file/find",
            json={
                "path": path,
                "glob": glob_pattern
            }
        )
        return ToolResult(**response.json())

    async def file_upload(self, file_data: BinaryIO, path: str, filename: str = None) -> ToolResult:
        """Upload file to sandbox
        
        Args:
            file_data: File content as binary stream
            path: Target file path in sandbox
            filename: Original filename (optional)
            
        Returns:
            Upload operation result
        """
        # Prepare form data for upload
        files = {"file": (filename or "upload", file_data, "application/octet-stream")}
        data = {"path": path}
        
        response = await self._request(
            "POST", f"{self.base_url}/api/v1/file/upload",
            files=files,
            data=data
        )
        return ToolResult(**response.json())

    async def file_download(self, path: str) -> BinaryIO:
        """Download file from sandbox
        
        Args:
            path: File path in sandbox
            
        Returns:
            File content as binary stream
        """
        response = await self._request(
            "GET", f"{self.base_url}/api/v1/file/download",
            params={"path": path}
        )
        response.raise_for_status()
        
        # Return the response content as a BinaryIO stream
        # TODO: change to real stream
        return io.BytesIO(response.content)
    
    async def destroy(self) -> bool:
        """Destroy sandbox (Docker container; no-op in remote gateway mode)"""
        try:
            self._ready = False
            if self._probe_client:
                await self._probe_client.aclose()
            if self.client:
                await self.client.aclose()
            # Remote gateway sandboxes are shared persistent machines —
            # there is nothing to destroy locally.
            if self._is_remote_gateway:
                return True
            if self._container_name:
                docker_client = docker.from_env()
                docker_client.containers.get(self._container_name).remove(force=True)
            return True
        except Exception as e:
            logger.error(f"Failed to destroy Docker sandbox: {str(e)}")
            return False
    
    async def get_browser(self) -> Browser:
        """Get browser instance

        Returns a browser implementation connected to the sandbox's Chrome via CDP.
        The concrete implementation is selected by the BROWSER_ENGINE setting:
          - "browser_use" → BrowserUseBrowser  (default)
          - "playwright"  → PlaywrightBrowser
        Both emit the same tool payload shape.
        """
        settings = get_settings()
        engine = (settings.browser_engine or "browser_use").lower().strip()
        if engine == "playwright":
            logger.info("Using PlaywrightBrowser engine for CDP URL: %s", self.cdp_url)
            return PlaywrightBrowser(self.cdp_url)
        logger.info("Using BrowserUseBrowser engine for CDP URL: %s", self.cdp_url)
        return BrowserUseBrowser(self.cdp_url)

    @staticmethod
    @alru_cache(maxsize=128, typed=True)
    async def _resolve_hostname_to_ip(hostname: str) -> str:
        """Resolve hostname to IP address
        
        Args:
            hostname: Hostname to resolve
            
        Returns:
            Resolved IP address, or None if resolution fails
            
        Note:
            This method is cached using LRU cache with a maximum size of 128 entries.
            The cache helps reduce repeated DNS lookups for the same hostname.
        """
        # Full URL (remote gateway mode): no DNS resolution needed
        if hostname.startswith(("http://", "https://")):
            return hostname
        try:
            # First check if hostname is already in IP address format
            try:
                socket.inet_pton(socket.AF_INET, hostname)
                # If successfully parsed, it's an IPv4 address format, return directly
                return hostname
            except OSError:
                # Not a valid IP address format, proceed with DNS resolution
                pass
                
            # Use socket.getaddrinfo for DNS resolution
            addr_info = socket.getaddrinfo(hostname, None, family=socket.AF_INET)
            # Return the first IPv4 address found
            if addr_info and len(addr_info) > 0:
                return addr_info[0][4][0]  # Return sockaddr[0] from (family, type, proto, canonname, sockaddr), which is the IP address
            return None
        except Exception as e:
            # Log error and return None on failure
            logger.error(f"Failed to resolve hostname {hostname}: {str(e)}")
            return None

    @classmethod
    async def create(cls) -> Sandbox:
        """Create a new sandbox instance
        
        Returns:
            New sandbox instance
        """
        settings = get_settings()

        if settings.sandbox_address:
            # Full URL (remote gateway mode): pass through untouched
            if settings.sandbox_address.startswith(("http://", "https://")):
                return DockerSandbox(ip=settings.sandbox_address)
            # Chrome CDP needs IP address
            ip = await cls._resolve_hostname_to_ip(settings.sandbox_address)
            return DockerSandbox(ip=ip)
    
        return await asyncio.to_thread(DockerSandbox._create_task)
    
    @classmethod
    @alru_cache(maxsize=128, typed=True)
    async def get(cls, id: str) -> Sandbox:
        """Get sandbox by ID
        
        Args:
            id: Sandbox ID
            
        Returns:
            Sandbox instance
        """
        settings = get_settings()
        if settings.sandbox_address:
            if settings.sandbox_address.startswith(("http://", "https://")):
                return DockerSandbox(ip=settings.sandbox_address, container_name=id)
            ip = await cls._resolve_hostname_to_ip(settings.sandbox_address)
            return DockerSandbox(ip=ip, container_name=id)

        docker_client = docker.from_env()
        container = docker_client.containers.get(id)
        container.reload()
        
        ip_address = cls._get_container_ip(container)
        logger.info(f"IP address: {ip_address}")
        return DockerSandbox(ip=ip_address, container_name=id)
