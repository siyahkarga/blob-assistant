"""Blob Assistant capabilities loader — imports all built-in tool modules to register them."""

from __future__ import annotations

import logging

log = logging.getLogger("my_assistant.capabilities")

_LOADED = False


def load_all_capabilities() -> None:
    global _LOADED
    if _LOADED:
        return
    for mod in (
        "capabilities.system_tools",
        "capabilities.code_tools",
        "capabilities.ui_widgets",
        "capabilities.task_tools",
        "capabilities.subagent_tools",
        "capabilities.interaction_tools",
        "capabilities.secret_vault",
        "capabilities.contact_tools",
        "capabilities.web_tools",
        "capabilities.browser_controller",
        "capabilities.desktop_control",
        "capabilities.gui_agent",
        "capabilities.blender_bridge",
        "capabilities.comfyui_studio",
        "capabilities.app_discovery",
        "capabilities.meta_tools",
        "capabilities.docs_tools",
        "capabilities.advisor_tools",
        "capabilities.agent_messaging",
        "capabilities.skill_tools",
        "capabilities.schedule_tools",
    ):
        try:
            __import__(mod)
        except Exception as exc:
            log.warning("Capability module '%s' failed to load: %s", mod, exc)
    _LOADED = True
