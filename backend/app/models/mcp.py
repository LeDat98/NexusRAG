"""
Outside MCP servers a workspace connects to (F4), the tools they offer, and
every call the chat agent made or asked to make.

* ``McpServer``: added by a workspace owner. ``auth_value_enc`` is the value
  of one auth header, Fernet-encrypted like the workspace API key, and never
  returned. ``min_role``: who may use its tools (``editor`` or ``viewer``).
* ``McpTool``: one tool as the server described it. ``def_hash`` is the
  sha256 of the whole definition last read; ``reviewed_hash`` the one an
  owner approved. The model only sees the reviewed definition, and a tool is
  usable only while both hashes match (``status`` ``ok``). ``policy``:
  ``off``, ``ask`` (the user approves each call) or ``auto``.
* ``McpCall``: one call, or one request to call. ``args`` are kept so that
  an approval sends exactly what the user saw. ``status``: ``pending``,
  ``approved``, ``denied``, ``expired``, ``ran``, ``failed`` or ``blocked``.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class McpServer(Base):
    __tablename__ = "mcp_servers"
    __table_args__ = (UniqueConstraint("workspace_id", "name", name="uq_mcp_servers_workspace_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    name: Mapped[str] = mapped_column(String(32), nullable=False)
    url: Mapped[str] = mapped_column(String(2000), nullable=False)
    auth_header: Mapped[str | None] = mapped_column(String(100), nullable=True, default=None)
    auth_value_enc: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    min_role: Mapped[str] = mapped_column(String(10), nullable=False, default="editor")
    # what the server said about itself at initialize (untrusted, shown only)
    server_name: Mapped[str | None] = mapped_column(String(200), nullable=True, default=None)
    server_version: Mapped[str | None] = mapped_column(String(100), nullable=True, default=None)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, default=None)
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True, default=None)
    created_by: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    # installed from a connector of the organization's catalog (F5); None = added by hand
    catalog_item_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("catalog_items.id", ondelete="SET NULL"), nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class McpTool(Base):
    __tablename__ = "mcp_tools"
    __table_args__ = (UniqueConstraint("server_id", "name", name="uq_mcp_tools_server_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    server_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("mcp_servers.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    # the whole definition last read from the server (see services.mcp.tool_definition)
    definition: Mapped[dict] = mapped_column(JSON, nullable=False)
    def_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    # the definition an owner approved, which the model is shown
    reviewed: Mapped[dict | None] = mapped_column(JSON, nullable=True, default=None)
    reviewed_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, default=None)
    policy: Mapped[str] = mapped_column(String(8), nullable=False, default="off")
    # ok, changed (definition differs from the reviewed one), gone (no longer offered)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="ok")
    flags: Mapped[list | None] = mapped_column(JSON, nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class McpCall(Base):
    __tablename__ = "mcp_calls"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    server_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("mcp_servers.id", ondelete="SET NULL"), nullable=True, index=True, default=None,
    )
    chat_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("chats.id", ondelete="CASCADE"), nullable=True, index=True, default=None,
    )
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True, default=None)
    server_name: Mapped[str] = mapped_column(String(32), nullable=False)
    tool_name: Mapped[str] = mapped_column(String(128), nullable=False)
    args: Mapped[dict | None] = mapped_column(JSON, nullable=True, default=None)
    # why the user was asked: policy, document_content, long_args, limit
    ask_reason: Mapped[str | None] = mapped_column(String(20), nullable=True, default=None)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="pending")
    ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True, default=None)
    ms: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    result_chars: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    error: Mapped[str | None] = mapped_column(String(300), nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, default=None)
