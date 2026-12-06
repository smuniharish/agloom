export type RegisterStatus =
  | "recorded"
  | "awaiting_approval"
  | "rejected"
  | "expired"
  | "outcome_unknown";

export async function postJson<T>(url: string, body: unknown): Promise<T> {
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body)
  });
  if (!response.ok) {
    const detail = await response.json().catch(() => null);
    throw new Error(detail?.detail ?? `Request failed with status ${response.status}`);
  }
  return (await response.json()) as T;
}

export function runner(
  setBusy: (busy: boolean) => void,
  setError: (error: string) => void
): (action: () => Promise<void>) => Promise<void> {
  return async (action) => {
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The request failed");
    } finally {
      setBusy(false);
    }
  };
}
