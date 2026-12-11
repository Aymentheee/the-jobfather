"""Human-in-the-loop application-form filling: deterministic for Greenhouse /
Lever / Ashby, browser-use agent for anything else."""

from .agent import ApplyResult, apply_to_job, form_for

__all__ = ["apply_to_job", "ApplyResult", "form_for"]
