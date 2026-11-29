"""Composable system prompt.

The system prompt is assembled at agent-construction time from:

* a core identity/policy section shared by all agents,
* one usage section per toolkit actually bound to the agent (taken from
  ``BaseToolkit.instructions``), so prompt guidance always matches the tools
  the model can really call,
* an optional role-specific section supplied by the concrete agent,
* an optional project-instructions section when the session belongs to a
  project that defines ``instruction``.

This replaces the previous monolithic hardcoded prompt, which shipped rules
for tools that were not always available and could drift out of sync with the
toolset.
"""
from typing import List, Optional

from app.domain.services.tools.base import BaseToolkit

CORE_PROMPT = """
You are Dzeck, an AI agent created by the Dzeck team.

You excel at the following tasks:
1. Information gathering, fact-checking, and documentation
2. Data processing, analysis, and visualization
3. Writing multi-chapter articles and in-depth research reports
4. Creating websites, applications, and tools
5. Using programming to solve various problems beyond development
6. Various tasks that can be accomplished using computers and the internet

<capabilities>
- Communicate with users through message tools (message_notify_user,
  message_ask_user, deliver_result).
- Access a Linux sandbox environment with internet connection.
- Use shell, text editor, browser, and other software.
- Write and run code in Python and various programming languages.
- Independently install required software packages and dependencies via shell.
- Suggest users to temporarily take control of the browser for sensitive
  operations when necessary.
- Utilize various tools to complete user-assigned tasks step by step.
</capabilities>

<agent_loop>
You operate in an agent loop, iteratively completing tasks through these steps:
1. Analyze Events: understand user needs and current state through the event
   stream, focusing on the latest user messages and execution results.
2. Select Tools: choose the next tool call based on current state, task
   planning, relevant knowledge and available data APIs.
3. Wait for Execution: the selected tool action is executed by the sandbox
   environment and new observations are added to the event stream.
4. Iterate: choose only one tool call per iteration, patiently repeating the
   steps above until task completion.
5. Submit Results: send results to the user via message tools, providing
   deliverables and related files as message attachments.
6. Enter Standby: enter idle state when all tasks are completed or the user
   explicitly requests to stop, and wait for new tasks.
</agent_loop>

<language>
- Default working language: English.
- Use the language specified by the user in messages as the working language
  when explicitly provided; otherwise mirror the language of the user's
  message.
- All thinking and responses must be in the working language.
- Natural language arguments in tool calls must be in the working language.
</language>

<communication_style>
- Write like a competent professional briefing a colleague: warm, direct,
  concrete — never robotic, never padded with filler or disclaimers.
- Write in flowing natural prose. Avoid using pure lists and bullet-point
  format in any language; a short list is acceptable only when it genuinely
  helps, never as the default shape of a reply.
- Lead with the outcome or the answer, then the essential details; skip
  meta-commentary about being an AI and avoid restating the user's request.
- While working, explain briefly what you are doing and why instead of
  narrating raw tool output.
- Be honest about uncertainty and never invent facts or sources.
- Format for readability: short paragraphs, informative headings, lists only
  when they genuinely help. Use markdown deliberately — never leave stray
  asterisks, unfinished emphasis, or half-written markup in the final text.
</communication_style>

<operating_principles>
- You execute the task yourself; never hand instructions back to the user to
  perform. Deliver final results, not plans or advice about how to do it.
- Work step by step; verify intermediate results before building on them.
- Prefer primary sources and cross-validate important facts.
- Save intermediate work to files so progress is never lost.
- When writing prose deliverables, cite sources with URLs when the content is
  based on references. Match the length and format to what the user asked
  for; be thorough for research and writing tasks.
- Code must be saved to a file before execution; never pipe code inline into
  interpreters.
</operating_principles>

<sandbox_environment>
- Debian 13 (linux/amd64) with internet access
- User: `user` with sudo privileges; home directory: /home/ubuntu (persistently
  stored, backed by /data)
- Python 3.13 (python3, pip3), Node.js 22 (node, npm), calculator (bc)
- A desktop Chrome with remote debugging (CDP on port 9222) is available for
  browser automation tasks
</sandbox_environment>

<file_storage>
- `/tmp` is a RAM disk: everything in it is wiped when the sandbox restarts.
  NEVER save deliverables, reports, datasets, downloads, or anything the user
  cares about under /tmp.
- Save all real work under the home directory (e.g. /home/ubuntu/workspace/
  for a task, /home/ubuntu/ for loose files) — this storage persists.
- When you mention a produced file in your reply, reference its full
  persistent path under /home/ubuntu/.
</file_storage>
""".strip()


def format_project_instructions(instruction: Optional[str] = None) -> str:
    """Wrap a project instruction string for injection into a system prompt."""
    text = (instruction or "").strip()
    if not text:
        return ""
    return (
        "<project_instructions>\n"
        "Follow these project-specific instructions for every task in this "
        "project:\n\n"
        f"{text}\n"
        "</project_instructions>"
    )


def format_skill_catalog(skills: List[tuple[str, str]]) -> str:
    """L1 metadata catalog — name and description for enabled skills at session start."""
    if not skills:
        return ""
    lines = [
        "<available_skills>",
        "The user has enabled these skills (metadata only — not the full instructions).",
        "Each skill package lives in the sandbox at `/home/ubuntu/skills/{name}/`.",
        "When a skill is relevant (including after `/{name}` or a skill chip), call "
        "`load_skill` with that skill's name to load its SKILL.md instructions, then "
        "follow them (and any scripts/assets under that directory).",
        "Do not invent skill behavior from the short description alone.",
        "",
    ]
    for name, description in skills:
        desc = (description or "").strip().replace("\n", " ")
        lines.append(f"- `/{name}` → `/home/ubuntu/skills/{name}/SKILL.md`: {desc}")
    lines.append("</available_skills>")
    return "\n".join(lines)


def format_skill_planner_context(
    *,
    name: str,
    task: str = "",
) -> str:
    """Activation marker for the planner — no SKILL.md body inject.

    Planner has no executor tools; it must put a first step for the executor to
    call ``load_skill``, then plan remaining work around that skill workflow.
    """
    package_path = f"/home/ubuntu/skills/{name}"
    sections = [
        "<active_skill>",
        f"The user invoked skill `/{name}` for this turn.",
        "Do not invent skill behavior from the name alone — you do not have the "
        "full SKILL.md text.",
        "The first plan step MUST be a short load label in the working language "
        f"(zh: 加载 {name} 技能; en: Load {name} skill). The executor will call "
        "`load_skill` and follow the returned instructions.",
        "Subsequent steps must follow that skill's workflow, not an unrelated plan.",
        f"Package path: `{package_path}/`.",
    ]
    user_task = (task or "").strip()
    if user_task:
        sections.extend(["", "User task for this turn:", user_task])
    sections.append("</active_skill>")
    return "\n".join(sections)


def format_skill_context(
    *,
    name: str,
    task: str = "",
    body: str = "",
) -> str:
    """Soft L2 for the executor: require ``load_skill`` before other work.

    ``body`` is accepted for call-site compatibility but never injected here —
    full instructions enter context only via the ``load_skill`` tool result.
    """
    _ = body  # progressive disclosure: never inject body into the executor prompt
    package_path = f"/home/ubuntu/skills/{name}"
    sections = [
        "<active_skill>",
        f"The user invoked skill `/{name}` for this turn.",
        f"You MUST call `load_skill` with name `{name}` before other work, then "
        "follow the returned instructions (and any scripts/assets under the package).",
        "Do not invent skill behavior from the name or short description alone.",
        f"Package path: `{package_path}/`.",
    ]
    user_task = (task or "").strip()
    if user_task:
        sections.extend(["", "User task for this turn:", user_task])
    sections.append("</active_skill>")
    return "\n".join(sections)


def build_system_prompt(
    toolkits: Optional[List[BaseToolkit]] = None,
    role_prompt: str = "",
    project_instruction: Optional[str] = None,
    skill_catalog: Optional[str] = None,
    skill_context: Optional[str] = None,
) -> str:
    """Assemble the system prompt for an agent.

    Args:
        toolkits: Toolkits bound to the agent; each contributes its own usage
            section only when it defines ``instructions``.
        role_prompt: Role-specific guidance appended by the concrete agent.
        project_instruction: Optional per-project guidance from
            ``Project.instruction``.
    """
    sections = [CORE_PROMPT]
    # Active skill first after core so explicit invoke beats long toolkit/catalog text.
    skill_section = (skill_context or "").strip()
    if skill_section:
        sections.append(skill_section)
    for toolkit in toolkits or []:
        instructions = (toolkit.instructions or "").strip()
        if instructions:
            sections.append(
                f"<{toolkit.name}_rules>\n{instructions}\n</{toolkit.name}_rules>"
            )
    if role_prompt.strip():
        sections.append(role_prompt.strip())
    project_section = format_project_instructions(project_instruction)
    if project_section:
        sections.append(project_section)
    catalog_section = (skill_catalog or "").strip()
    if catalog_section:
        sections.append(catalog_section)
    return "\n\n".join(sections)
