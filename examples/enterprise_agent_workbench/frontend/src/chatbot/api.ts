import { request } from "../shared/http";

export type ChatResponse = {
  conversation_id: string;
  message_id: string;
  answer: string;
  order?: unknown;
  sources?: unknown;
  guardrail?: unknown;
};

export type FeedbackResponse = Record<string, unknown>;
export type Rating = "up" | "down";

const unreachable = "Could not reach the service. Check your connection and try again.";

export async function checkHealth(): Promise<void> {
  const health = await request<{ status: string; model_configured: boolean }>("/chat/health", unreachable);
  if (health.status !== "ok" || !health.model_configured) {
    throw new Error("The service needs a configured model provider.");
  }
}

export async function sendMessage(
  message: string,
  conversationId?: string,
  customerId?: string,
): Promise<ChatResponse> {
  return request<ChatResponse>("/chat", unreachable, {
    method: "POST",
    body: JSON.stringify({
      message,
      ...(conversationId ? { conversation_id: conversationId } : {}),
      ...(customerId ? { customer_id: customerId } : {}),
    }),
  });
}

export async function sendFeedback(
  messageId: string,
  rating?: Rating,
  correction?: string,
): Promise<FeedbackResponse> {
  return request<FeedbackResponse>("/chat/feedback", unreachable, {
    method: "POST",
    body: JSON.stringify({
      message_id: messageId,
      ...(rating ? { rating } : {}),
      ...(correction ? { correction } : {}),
    }),
  });
}