import type { FileInfo } from '../api/file';

/** Wire agent_status from chat WS status_update (official Manus-aligned). */
export type AgentStatus = 'pending' | 'running' | 'waiting' | 'completed' | 'error';

/** Chat / session agent event over WebSocket (and history REST payloads). */
export type AgentEvent = {
  event: 'tool' | 'step' | 'message' | 'message_delta' | 'error' | 'done' | 'title' | 'wait' | 'plan' | 'attachments' | 'status_update' | 'terminal_update' | 'file_update';
  data: ToolEventData | StepEventData | MessageEventData | MessageDeltaEventData | ErrorEventData | DoneEventData | TitleEventData | WaitEventData | PlanEventData | StatusUpdateEventData | TerminalUpdateEventData | FileUpdateEventData;
}

export interface BaseEventData {
  event_id: string;
  timestamp: number;
}

export interface StatusUpdateEventData extends BaseEventData {
  agent_status: AgentStatus;
}

/** Official Manus ``terminalUpdate`` — live shell console push. */
export interface TerminalUpdateEventData extends BaseEventData {
  shell_id: string;
  output: unknown;
  description?: string | null;
}

/** Official text_editor / file panel content push. */
export interface FileUpdateEventData extends BaseEventData {
  path: string;
  content: string;
  old_content?: string | null;
  file?: FileInfo | null;
}

export interface ToolEventData extends BaseEventData {
  tool_call_id: string;
  name: string;
  status: "calling" | "called";
  function: string;
  args: {[key: string]: any};
  content?: any;
  /** Official StandardToolUsed timeline label (NL action), not file path. */
  brief?: string | null;
}

export interface StepEventData extends BaseEventData {
  status: "pending" | "running" | "completed" | "failed"
  id: string
  description: string
  /** Present when the step finished with a concrete outcome. */
  result?: string
}

export interface MessageEventData extends BaseEventData {
  content: string;
  role: "user" | "assistant";
  attachments: FileInfo[];
  /** Skill chips invoked with this user turn (composer → chat detail). */
  required_skills?: { id: string; name: string }[];
  /** Structured UI hints (e.g. chat→agent mode confirmation buttons). */
  metadata?: {
    agent_mode_request?: boolean;
    task?: string;
    confirm_label?: string;
    cancel_label?: string;
  } | null;
  /** Groups the final message with its streamed message_delta chunks. */
  message_id?: string | null;
}

/** Live assistant streaming chunk — appended into the matching live bubble. */
export interface MessageDeltaEventData extends BaseEventData {
  role: "assistant";
  delta: string;
  message_id: string;
}

export interface ErrorEventData extends BaseEventData {
  error: string;
}

export type DoneEventData = BaseEventData

export type WaitEventData = BaseEventData

export interface TitleEventData extends BaseEventData {
  title: string;
}

export interface PlanEventData extends BaseEventData {
  steps: StepEventData[];
}
