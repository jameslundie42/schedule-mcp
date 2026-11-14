from .events import register_event_tools
from .projects import register_project_tools
from .schedule import register_schedule_tools
from .tasks import register_task_tools


def register_all(mcp) -> None:
    register_event_tools(mcp)
    register_task_tools(mcp)
    register_schedule_tools(mcp)
    register_project_tools(mcp)


__all__ = [
    "register_all",
    "register_event_tools",
    "register_project_tools",
    "register_schedule_tools",
    "register_task_tools",
]
