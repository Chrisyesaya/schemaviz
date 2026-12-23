"""The local graphical interface. It uses the same SDK as the command line."""

from .server import GuiServer, serve

__all__ = ["GuiServer", "serve"]
