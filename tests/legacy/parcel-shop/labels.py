# Example legacy implementation. Scanned as text only.
ORDER_LABELS = {
    "processing": "Getting ready",
    "shipped": "On its way",
    "delivered": "Delivered",
    "cancelled": "Cancelled",
}


def order_label(client, status: str):
    return client.responses.create(
        model="gpt-4.1-mini",
        instructions=f"Return only the exact label from {ORDER_LABELS}.",
        input=status,
    ).output_text
