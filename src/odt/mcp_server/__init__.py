"""``odt mcp``: ODT for a coding agent on the same computer (DESIGN §18).

- ``server``: the MCP tools, over stdio;
- ``jobs``: validating and submitting a plan, and the path rules;
- ``reads``: what the agent may look at;
- ``commands``: ``odt mcp`` and ``odt plan``.

It opens no socket, makes no request and starts no process. Plans go through
``odt.planspec`` and run control through ``odt.engine``.
"""
