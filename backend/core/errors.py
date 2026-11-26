"""errors.py - the exception vocabulary used across the project."""


class AgentError(Exception):
    """Base class for every error this project raises on purpose."""


class ValidationError(AgentError):
    """Data (an LLM reply, a slot list, a todo item...) is malformed."""


class ToolError(AgentError):
    """A tool refused to run or failed. The message is fed back to the LLM."""


class ToolValidationError(ToolError):
    """Unknown tool, wrong/missing arguments, or a failed precondition."""


class StalePreconditionError(ToolValidationError):
    """The files this action depends on changed while it was running."""


class AllFallbacksExhausted(AgentError):
    """Every model in the fallback chain failed. user_message says when limits reset."""

    def __init__(self, user_message: str):
        super().__init__(user_message)
        self.user_message = user_message


class ActionAborted(AgentError):
    """The controller stopped an action. Staged changes are discarded, never saved."""

    def __init__(self, reason: str, user_message: str):
        super().__init__(reason)
        self.reason = reason
        self.user_message = user_message


class LimitReached(AgentError):
    """A per-day limit was hit. The message says what and when it resets."""
