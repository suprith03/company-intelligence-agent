from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Evidence(BaseModel):
    model_config = ConfigDict(extra="forbid")
    claim: str = Field(min_length=1, max_length=500)
    signal_id: int
    signal_source: str = Field(min_length=1, max_length=2048)
    excerpt: str = Field(min_length=1, max_length=500)


class JudgeResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fit_verdict: Literal["STRONG_FIT", "MODERATE_FIT", "WEAK_FIT", "UNKNOWN"]
    confidence: float = Field(ge=0, le=1, allow_inf_nan=False)
    reasoning: str = Field(min_length=1, max_length=2000)
    evidence: list[Evidence] = Field(max_length=10)
    follow_up_question: str = Field(min_length=1, max_length=500)

    @field_validator("reasoning", "follow_up_question")
    @classmethod
    def non_blank(cls, value):
        if not value.strip():
            raise ValueError("must not be blank")
        return value
