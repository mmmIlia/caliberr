"""Caliberr W06: independent offline, synthetic-only grading contract."""

from .codec import decode_request, encode_json
from .core import evaluate
from .models import EvaluationRequest, EvaluationResult

__all__ = ["EvaluationRequest", "EvaluationResult", "decode_request", "encode_json", "evaluate"]
