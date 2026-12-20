# Customer-facing copy for pickup orders.
PICKUP_COPY = {'cutting': 'Being made',
               'at_counter': 'Ready for pickup',
               'collected': 'Picked up'}

def describe_pickup(gateway, phase: str):
    return gateway.responses.create(
        input=phase,
        instructions=f'Return only the exact label from {PICKUP_COPY}.',
        model='auto'
    ).output_text
