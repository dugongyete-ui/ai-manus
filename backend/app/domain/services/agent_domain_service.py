from typing import Optional, AsyncGenerator, List
import logging
from datetime import datetime
from app.domain.models.session import Session, SessionStatus, TaskMode
from app.domain.external.sandbox import Sandbox
from app.domain.external.search import SearchEngine
from app.domain.models.event import BaseEvent, ErrorEvent, DoneEvent, MessageEvent, WaitEvent, AgentEvent
from pydantic import TypeAdapter
from app.domain.repositories.agent_repository import AgentRepository
from app.domain.repositories.session_repository import SessionRepository
from app.domain.services.agent_task_runner import AgentTaskRunnerFactory
from app.domain.external.task import Task
from typing import Type
from app.domain.external.file import FileStorage
from app.domain.external.llm import LLM
from app.domain.models.file import FileInfo
from app.domain.repositories.mcp_repository import MCPRepository

# Setup logging
logger = logging.getLogger(__name__)

class AgentDomainService:
    """
    Agent domain service, responsible for coordinating the work of planning agent and execution agent
    """
    
    def __init__(
        self,
        agent_repository: AgentRepository,
        session_repository: SessionRepository,
        sandbox_cls: Type[Sandbox],
        task_cls: Type[Task],
        file_storage: FileStorage,
        mcp_repository: MCPRepository,
        llm: LLM,
        search_engine: Optional[SearchEngine] = None,
    ):
        self._repository = agent_repository
        self._session_repository = session_repository
        self._sandbox_cls = sandbox_cls
        self._search_engine = search_engine
        self._task_cls = task_cls
        self._file_storage = file_storage
        self._mcp_repository = mcp_repository
        self._llm = llm
        logger.info("AgentDomainService initialization completed")
            
    async def shutdown(self) -> None:
        """Clean up all Agent's resources"""
        logger.info("Starting to close all Agents")
        await self._task_cls.destroy()
        logger.info("All agents closed successfully")

    async def _create_task(self, session: Session) -> Task:
        """Create a new agent task."""
        is_chat = session.task_mode == TaskMode.CHAT
        sandbox = None
        sandbox_id = session.sandbox_id
        if sandbox_id:
            sandbox = await self._sandbox_cls.get(sandbox_id)
        # Chat (Lite) mode never touches the sandbox: replies are single-shot
        # LLM calls, so the task can run even when no sandbox is reachable.
        if not sandbox and not is_chat:
            sandbox = await self._sandbox_cls.create()
            session.sandbox_id = sandbox.id
            await self._session_repository.save(session)

        params = AgentTaskRunnerFactory.build_params(
            session_id=session.id,
            agent_id=session.agent_id,
            user_id=session.user_id,
            sandbox_id=session.sandbox_id if not is_chat else None,
        )
        task = self._task_cls.create(params)
        session.task_id = task.id
        await self._session_repository.save(session)

        return task
        
    async def _get_task(self, session: Session) -> Optional[Task]:
        """Get a task for the given session"""

        task_id = session.task_id
        if not task_id:
            return None
        
        return await self._task_cls.get(task_id)

    async def stop_session(self, session_id: str) -> None:
        """Stop a session"""
        session = await self._session_repository.find_by_id(session_id)
        if not session:
            logger.error(f"Attempted to stop non-existent Session {session_id}")
            raise RuntimeError("Session not found")
        task = await self._get_task(session)
        if task:
            await task.cancel()
        await self._session_repository.update_status(session_id, SessionStatus.COMPLETED)

    async def chat(
        self,
        session_id: str,
        user_id: str,
        message: Optional[str] = None,
        timestamp: Optional[datetime] = None,
        latest_event_id: Optional[str] = None,
        attachments: Optional[List[FileInfo]] = None,
        required_skills: Optional[List[dict]] = None,
    ) -> AsyncGenerator[BaseEvent, None]:
        """
        Chat with an agent
        """

        try:
            session = await self._session_repository.find_by_id_and_user_id(session_id, user_id)
            if not session:
                logger.error(f"Attempted to chat with non-existent Session {session_id} for user {user_id}")
                raise RuntimeError("Session not found")

            task = await self._get_task(session)

            if message:
                # The task registry is process-local: after a backend restart
                # (deploy, machine pause/resume) `task_id` may point to a task
                # that no longer exists while Mongo still says RUNNING. A
                # session left in that state would crash on every new message
                # (`task.run()` on None) and never answer again. Revive it.
                task_alive = False
                if task is not None:
                    try:
                        task_alive = not await task.is_done()
                    except Exception:
                        task_alive = False
                if session.status == SessionStatus.RUNNING and not task_alive:
                    logger.warning(
                        f"Session {session_id} stuck in RUNNING with no live task — "
                        f"reviving (stale status from a backend restart?)"
                    )
                    await self._session_repository.update_status(
                        session_id, SessionStatus.COMPLETED
                    )
                    session.status = SessionStatus.COMPLETED
                if session.status != SessionStatus.RUNNING:
                    task = await self._create_task(session)
                    if not task:
                        raise RuntimeError("Failed to create task")
                
                await self._session_repository.update_latest_message(session_id, message, timestamp or datetime.now())

                message_event = MessageEvent(
                    message=message, 
                    role="user", 
                    attachments=attachments,
                    required_skills=required_skills,
                )

                event_id = await task.input_stream.put(message_event.model_dump_json())

                message_event.id = event_id
                await self._session_repository.add_event(session_id, message_event)
                
                await task.run()
                logger.debug(f"Put message into Session {session_id}'s event queue: {message[:50]}...")
            
            logger.info(f"Session {session_id} started")
            logger.debug(f"Session {session_id} task: {task}")
           
            while task:
                # Check done state before reading so buffered events are
                # fully drained even if the task finished in the meantime
                task_done = await task.is_done()
                event_id, event_str = await task.output_stream.get(start_id=latest_event_id, block_ms=1000)
                if event_str is None:
                    if task_done:
                        logger.debug(f"Session {session_id}'s task is done and event queue is drained")
                        break
                    logger.debug(f"No event found in Session {session_id}'s event queue")
                    continue
                latest_event_id = event_id
                event = TypeAdapter(AgentEvent).validate_json(event_str)
                event.id = event_id
                logger.debug(f"Got event from Session {session_id}'s event queue: {type(event).__name__}")
                await self._session_repository.update_unread_message_count(session_id, 0)
                yield event
                if isinstance(event, DoneEvent):
                    # Only end the stream when this Done really closes the
                    # session: another message may already be queued behind
                    # this turn (or this Done may belong to the PREVIOUS turn
                    # if our message was queued mid-turn). Breaking on the
                    # first Done made the queued message's reply stream into
                    # a closed generator — the client never received it and
                    # stayed on "Thinking" forever.
                    if await task.input_stream.is_empty() and await task.is_done():
                        break
                    continue
                if isinstance(event, ErrorEvent):
                    # Non-fatal: keep the stream open so transient errors
                    # (e.g. sandbox hiccups) don't kill the whole chat. The
                    # loop still exits once the task finishes and drains.
                    logger.warning(f"Session {session_id} emitted non-fatal ErrorEvent")
                    continue
                if isinstance(event, WaitEvent):
                    break
            
            logger.info(f"Session {session_id} completed")

        except Exception as e:
            logger.exception(f"Error in Session {session_id}")
            event = ErrorEvent(error=str(e))
            await self._session_repository.add_event(session_id, event)
            yield event # TODO: raise api exception
        finally:
            await self._session_repository.update_unread_message_count(session_id, 0)