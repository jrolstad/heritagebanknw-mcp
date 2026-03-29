#!/usr/bin/env python3
"""Heritage Bank NW MCP Server - read-only access to Heritage Bank NW account data via browser automation."""

import os
from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP

load_dotenv()

mcp = FastMCP("heritagebanknw")


@mcp.tool()
async def get_accounts() -> list[dict]:
    """
    Get all Heritage Bank NW accounts with current and available balances.

    Returns a list of accounts including name, account number, current balance,
    available balance, YTD interest, and the account ID needed for get_transactions.
    """
    from heritagebanknw_client import get_accounts as _get_accounts
    return await _get_accounts()


@mcp.tool()
async def get_balance(account_id: str) -> dict | None:
    """
    Get the current and available balance for a single Heritage Bank NW account.

    Args:
        account_id: The account ID (obtained from get_accounts).

    Returns the account with its balance details, or None if not found.
    """
    from heritagebanknw_client import get_balance as _get_balance
    return await _get_balance(account_id)


@mcp.tool()
async def get_transactions(account_id: str, days: int = 30) -> list[dict]:
    """
    Get recent transactions for a Heritage Bank NW account.

    Args:
        account_id: The account ID (obtained from get_accounts).
        days: Number of days of history to retrieve (default: 30).

    Returns a list of transactions with date, description, amount, type, and running balance.
    """
    from heritagebanknw_client import get_transactions as _get_transactions
    return await _get_transactions(account_id, days)


if __name__ == "__main__":
    mcp.run()
