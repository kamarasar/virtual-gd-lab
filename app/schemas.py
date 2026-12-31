from __future__ import annotations

from typing import List, Optional
from pydantic import BaseModel, Field


# --- Auth / Users ---

class LoginRequest(BaseModel):
    user_id: str = Field(..., min_length=1, max_length=64)


class UserOut(BaseModel):
    id: str
    name: str
    role: str


# --- Sessions ---

class CreateSessionRequest(BaseModel):
    topic: str = Field(..., min_length=2, max_length=300)
    duration_minutes: int = Field(..., ge=1, le=120)
    student_ids: List[str] = Field(..., min_length=2, max_length=6)


class ConsentRequest(BaseModel):
    consent: bool


# --- Evaluation review / edit ---

class ScoreSet(BaseModel):
    content_relevance: int = Field(..., ge=1, le=5)
    clarity_of_ideas: int = Field(..., ge=1, le=5)
    listening_and_response: int = Field(..., ge=1, le=5)
    leadership: int = Field(..., ge=1, le=5)
    participation: int = Field(..., ge=1, le=5)


class EditEvaluationRequest(BaseModel):
    final_scores: ScoreSet
    strengths: Optional[List[str]] = None
    improvements: Optional[List[str]] = None


# --- Gemini structured output schema ---

class GeminiScores(BaseModel):
    content_relevance: int = Field(
        ..., ge=1, le=5, description="Score 1-5 for relevance and depth of arguments on the topic."
    )
    clarity_of_ideas: int = Field(
        ..., ge=1, le=5, description="Score 1-5 for how clearly ideas are expressed despite ASR/accent/code-mixing."
    )
    listening_and_response: int = Field(
        ..., ge=1, le=5, description="Score 1-5 for acknowledging, building on, or thoughtfully responding to other speakers."
    )
    leadership: int = Field(
        ..., ge=1, le=5, description="Score 1-5 for guiding discussion, summarizing, encouraging quieter peers, or keeping focus."
    )


class GeminiEvidenceQuotes(BaseModel):
    content_relevance: str = Field(..., description="One short verbatim quote from the transcript justifying content_relevance.")
    clarity_of_ideas: str = Field(..., description="One short verbatim quote from the transcript justifying clarity_of_ideas.")
    listening_and_response: str = Field(..., description="One short verbatim quote from the transcript justifying listening_and_response.")
    leadership: str = Field(..., description="One short verbatim quote from the transcript justifying leadership.")


class StudentEvaluationAI(BaseModel):
    student_id: str = Field(..., description="Exact student_id from the transcript (never invent or alter).")
    scores: GeminiScores
    evidence_quotes: GeminiEvidenceQuotes
    strengths: List[str] = Field(..., description="Exactly 2 concise strengths grounded in the transcript.")
    improvements: List[str] = Field(..., description="Exactly 2 concise, actionable improvements grounded in the transcript.")
    insufficient_data: bool = Field(
        ..., description="True if the student spoke too little to fairly evaluate."
    )


class SessionEvaluationAI(BaseModel):
    evaluations: List[StudentEvaluationAI]
