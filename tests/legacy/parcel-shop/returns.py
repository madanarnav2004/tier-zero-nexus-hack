# This open-ended task must remain outside the approved lookup.
def explain_return(client, customer_message):
    return client.responses.create(
        model="gpt-4.1-mini",
        input=customer_message,
    ).output_text
