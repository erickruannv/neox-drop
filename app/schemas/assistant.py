from typing import Literal

from pydantic import Field, StrictBool, StrictInt, StrictStr

from app.schemas.common import WireModel


class AssistantRequest(WireModel):
    question: StrictStr = Field(min_length=3, max_length=500)


class AssistantSource(WireModel):
    n: StrictInt
    type: Literal["product", "guide"]
    title: StrictStr
    url: StrictStr | None
    content: StrictStr
    similarity: float


class AssistantAnswer(WireModel):
    answer: StrictStr
    sources: list[AssistantSource]
    timings: dict[str, int]
    usedLlm: StrictBool


class IndexStats(WireModel):
    embedded: StrictInt
    unchanged: StrictInt
    removed: StrictInt


class ReindexResult(WireModel):
    products: IndexStats
    guides: IndexStats
