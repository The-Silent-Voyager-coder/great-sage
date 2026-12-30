"""Default tool registration (spec §6, §7).

Phase 4 ships the foundational set: filesystem (list/stat/read/mkdir/write),
process (list/info), system (info), and shell (execute). Roadmap Phase C adds
the network set: network.fetch (bounded read-only HTTP GET), network.search
(web search results), network.webfetch (readable page content), homeassistant
states (read-only) + call (acts on the home, always ASK-gated). Laptop
control adds the gui set: screenshot (metadata unless saved) + click/type
(acts on the machine, always ASK-gated). The browser set opens validated
public http(s) URLs and searches in Chrome (ASK-gated). Tools intentionally
absent: filesystem delete and process terminate.
"""

from __future__ import annotations

from greatsage.tools.analysis_tools import AnalysisForecastTool
from greatsage.tools.browser_tools import BrowserOpenTool, BrowserSearchTool
from greatsage.tools.filesystem_tools import (
    FilesystemListTool,
    FilesystemMkdirTool,
    FilesystemReadTool,
    FilesystemSearchTool,
    FilesystemStatTool,
    FilesystemWriteTool,
)
from greatsage.tools.gui_tools import GuiClickTool, GuiScreenshotTool, GuiTypeTool
from greatsage.tools.homeassistant_tools import HomeAssistantCallTool, HomeAssistantStatesTool
from greatsage.tools.network_tools import (
    NetworkFetchTool,
    NetworkSearchTool,
    NetworkWebfetchTool,
)
from greatsage.tools.process_tools import ProcessInfoTool, ProcessListTool
from greatsage.tools.registry import ToolRegistry
from greatsage.tools.research_tools import NetworkResearchTool
from greatsage.tools.shell_tools import ShellExecuteTool
from greatsage.tools.system_tools import SystemInfoTool

DEFAULT_TOOL_CLASSES: tuple[type, ...] = (
    FilesystemListTool,
    FilesystemStatTool,
    FilesystemReadTool,
    FilesystemSearchTool,
    FilesystemMkdirTool,
    FilesystemWriteTool,
    ProcessListTool,
    ProcessInfoTool,
    SystemInfoTool,
    ShellExecuteTool,
    NetworkFetchTool,
    NetworkSearchTool,
    NetworkWebfetchTool,
    NetworkResearchTool,
    AnalysisForecastTool,
    BrowserOpenTool,
    BrowserSearchTool,
    HomeAssistantStatesTool,
    HomeAssistantCallTool,
    GuiScreenshotTool,
    GuiClickTool,
    GuiTypeTool,
)


def register_default_tools(registry: ToolRegistry) -> None:
    """Register every Phase 4 tool into `registry` (duplicates raise)."""
    for tool_class in DEFAULT_TOOL_CLASSES:
        registry.register(tool_class())
