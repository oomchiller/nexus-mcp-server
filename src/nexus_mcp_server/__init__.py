"""MCP server for Sonatype Nexus Repository Manager."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("nexus-mcp-server")
except PackageNotFoundError:
    __version__ = "0.0.0"
