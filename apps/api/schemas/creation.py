import uuid

import msgspec


class CarouselPathParams(msgspec.Struct):
    carousel_id: uuid.UUID


class CarouselDocPatchBody(msgspec.Struct):
    title: str
    doc: dict
    caption: str = ""
    hashtags: list[str] = msgspec.field(default_factory=list)


class CarouselDocSavedSchema(msgspec.Struct):
    status: str
    updated_at: str
