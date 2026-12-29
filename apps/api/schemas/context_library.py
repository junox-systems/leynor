"""Msgspec schemas for ContextLibrary DMR endpoints."""

import uuid

import msgspec


class LibraryPathParams(msgspec.Struct):
    library_id: uuid.UUID


class SourcePathParams(msgspec.Struct):
    library_id: uuid.UUID
    source_id: uuid.UUID


class LibraryQueryParams(msgspec.Struct):
    tag: str = ""


class SourceQueryParams(msgspec.Struct):
    tag: str = ""


class ChunkQueryParams(msgspec.Struct):
    page: int = 1
    page_size: int = 50


class LibrarySchema(msgspec.Struct):
    id: uuid.UUID
    name: str
    tags: list[str]
    description: str
    brand_id: uuid.UUID | None
    campaign_id: uuid.UUID | None
    source_count: int
    chunk_count: int
    created_at: str
    updated_at: str


class LibraryCreateBody(msgspec.Struct):
    name: str
    tags: list[str] = msgspec.field(default_factory=list)
    brand_id: uuid.UUID | None = None
    campaign_id: uuid.UUID | None = None
    description: str = ""


class SourceSchema(msgspec.Struct):
    id: uuid.UUID
    library_id: uuid.UUID
    title: str
    tags: list[str]
    status: str
    chunk_count: int
    attempts: int
    error_message: str
    last_indexed_at: str | None
    created_at: str


class TextSourceCreateBody(msgspec.Struct):
    title: str
    body: str
    tags: list[str] = msgspec.field(default_factory=list)


class ChunkSchema(msgspec.Struct):
    id: uuid.UUID
    source_id: uuid.UUID
    chunk_index: int
    heading: str
    content: str
    char_count: int
    signal_score: float


class ChunkPageSchema(msgspec.Struct):
    total: int
    page: int
    page_size: int
    items: list[ChunkSchema]


class RetrieveBody(msgspec.Struct):
    query: str
    brand_id: uuid.UUID | None = None
    campaign_id: uuid.UUID | None = None
    tags: list[str] = msgspec.field(default_factory=list)
    limit: int = 18
    max_chars: int = 16000
    expand_neighbors: bool = True
    caller: str = "api"


class RetrieveResultSchema(msgspec.Struct):
    chunks: list[ChunkSchema]
    total_chars: int
    prompt_blocks: str


class StatusSchema(msgspec.Struct):
    status: str
