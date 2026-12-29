"""Request bodies read by hand: never more of one than the route takes."""

from fastapi import Request


class BodyTooLarge(Exception):
    def __init__(self, noun: str):
        self.noun = noun


async def read_capped(request: Request, limit: int, noun: str) -> bytes:
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise BodyTooLarge(noun)
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            raise BodyTooLarge(noun)
    return bytes(body)
