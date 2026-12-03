"""A support agent built directly on LangChain, before Agloom."""

from langchain.agents import create_agent
from langchain.chat_models import init_chat_model
from langchain_core.tools import tool

ORDERS = {
    "A-1001": {"status": "shipped", "total": 42},
    "A-1002": {"status": "late", "total": 250},
}


@tool
def lookup_order(order_id: str) -> dict:
    """Return the status and total of an order."""
    return ORDERS.get(order_id, {"status": "unknown"})


@tool
def refund(request_id: str, order_id: str, amount: int) -> str:
    """Refund part or all of an order."""
    return f"refunded {amount} on {order_id} ({request_id})"


@tool
def close_account(customer_id: str) -> str:
    """Close a customer account permanently."""
    return f"closed {customer_id}"


def build_agent():
    model = init_chat_model("openai:gpt-4.1-mini")
    return create_agent(model, tools=[lookup_order, refund, close_account])


if __name__ == "__main__":
    agent = build_agent()
    print(agent.invoke({"messages": [("user", "Where is order A-1002?")]}))
