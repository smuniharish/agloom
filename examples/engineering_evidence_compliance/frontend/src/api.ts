export type RegisterStatus =
  | "recorded"
  | "awaiting_approval"
  | "rejected"
  | "expired"
  | "outcome_unknown";

// The API token lives only in memory: it is never written to web storage, so a
// reload signs the user out.
let apiToken = "";

export function setApiToken(token: string): void {
  apiToken = token.trim();
}

function message(status: number, detail: unknown): string {
  if (status === 401) return "Enter a valid API token to continue.";
  if (typeof detail === "string") return detail;
  if (status === 403) return "Your role does not permit this action.";
  if (status === 422) return "The request was not valid.";
  return `Request failed with status ${status}`;
}

export async function postJson<T>(url: string, body: unknown): Promise<T> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (apiToken) headers.Authorization = `Bearer ${apiToken}`;
  const response = await fetch(url, {
    method: "POST",
    headers,
    credentials: "same-origin",
    body: JSON.stringify(body)
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(message(response.status, payload?.detail));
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
