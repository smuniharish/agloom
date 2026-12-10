type RunState = {
  status: string;
  execution_status: string;
  approval?: { action_id: string; decision?: string | null } | null;
};

const TERMINAL = new Set(["completed", "failed", "cancelled"]);

export async function reconcileRunEvent<T extends RunState>(
  event: { type: string; run?: RunState | null },
  readCurrent: () => Promise<T>,
): Promise<{ current: T; finished: boolean } | null> {
  const approvalEvent = event.type === "awaiting_approval";
  const terminalEvent = TERMINAL.has(event.type);
  if (!approvalEvent && !terminalEvent && !event.run) return null;

  // Replayed snapshots can predate a decision. Only the current run can end the follow.
  const current = await readCurrent();
  const actionId = event.run?.approval?.action_id;
  const approval = current.approval;
  const finished = approvalEvent
    ? current.execution_status === "paused" && current.status === "awaiting_approval" &&
      !!approval && !approval.decision && (actionId === undefined || actionId === approval.action_id)
    : terminalEvent && TERMINAL.has(current.execution_status);
  return { current, finished };
}
