from fastapi import Request


def context(request: Request):
    """Use the identity verified by the generic authentication boundary."""
    return request.state.context
