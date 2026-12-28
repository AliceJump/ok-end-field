"""Optional 720p combat. Only the worker loads native dependencies."""


class FrameUnavailable(RuntimeError):
    """A single capture or detection failed. Each combat phase defines how to recover."""
