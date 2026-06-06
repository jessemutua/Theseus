from typing import Optional, List, Dict, Any
from pydantic import BaseModel


class NewSessionResponse(BaseModel):
    session_id:    str
    title:         str
    turn_count:    int
    depth_display: str
    created_at:    float
    exhausted:     bool


class AskRequest(BaseModel):
    session_id: str
    question:   str


class AskResponse(BaseModel):
    status:              str
    session_id:          str
    session_depth:       int
    depth_display:       str
    exhausted:           bool
    can_answer:          bool
    reasoning:           str                  = ""
    steps:               list                 = []
    heading:             Optional[str]        = None
    subheading:          Optional[str]        = None
    evidence:            list                 = []
    opportunity:         Optional[str]        = None
    action:              Optional[str]        = None
    chart_spec:          Optional[dict]       = None
    suggested_followups: list                 = []
    intent:              Optional[Dict[str, Any]] = None
    result_ids:          List[str]            = []
    error:               Optional[str]        = None
    failed_step:         Optional[dict]       = None


class SessionSummary(BaseModel):
    session_id:    str
    title:         str
    turn_count:    int
    depth_display: str
    created_at:    float
    exhausted:     bool