"""mandate-chain: intent-bound, attenuating delegation chains for AI agents.

A mandate is a signed, short-lived grant from a principal to an agent.
Delegation can only *narrow* authority (actions, resources, scopes, amount,
expiry, depth). Every external action is gated on a verified chain, recorded
in a hash-chained receipt ledger, and — when possible — compensated in
reverse order on failure.

Pure Python standard library by default. No dependencies; Ed25519
signing is available via the optional ``cryptography`` extra.
"""

from .discovery import (
    ToolInfo,
    discover_tools,
    draft_mandate,
    draft_to_issue_kwargs,
)
from .executor import (
    ActionSpec,
    CompensationError,
    Executor,
    Gate,
    IrreversibleHold,
    Registry,
    Reversibility,
)
from .guard import Guard, guarded_tool
from .ledger import Ledger, Receipt
from .mandate import (
    BadSignature,
    BrokenChain,
    DepthExceeded,
    ExpiredMandate,
    IntentMismatch,
    Mandate,
    MandateError,
    RedelegationForbidden,
    RevokedMandate,
    WidenedAuthority,
    delegate,
    issue,
    verify_chain,
)
from .mcp_adapter import McpGuard, mcp_draft_mandate, mcp_tools_to_discovery
from .revocation import RevocationSet, SqliteRevocationStore
from .run_journal import RunStep, SqliteRunJournal
from .signing import (
    CryptographyUnavailable,
    Ed25519Signer,
    Ed25519Verifier,
    HmacSigner,
    Signer,
    Verifier,
)
from .sqlite_ledger import SqliteLedger

__version__ = "0.2.6"

__all__ = [
    "__version__",
    "Mandate",
    "MandateError",
    "BadSignature",
    "BrokenChain",
    "DepthExceeded",
    "ExpiredMandate",
    "IntentMismatch",
    "RedelegationForbidden",
    "RevokedMandate",
    "WidenedAuthority",
    "delegate",
    "issue",
    "verify_chain",
    "Ledger",
    "Receipt",
    "SqliteLedger",
    "RunStep",
    "SqliteRunJournal",
    "RevocationSet",
    "SqliteRevocationStore",
    "ActionSpec",
    "CompensationError",
    "Executor",
    "Gate",
    "IrreversibleHold",
    "Reversibility",
    "Registry",
    "ToolInfo",
    "discover_tools",
    "draft_mandate",
    "draft_to_issue_kwargs",
    "Guard",
    "guarded_tool",
    "McpGuard",
    "mcp_draft_mandate",
    "mcp_tools_to_discovery",
    "CryptographyUnavailable",
    "Ed25519Signer",
    "Ed25519Verifier",
    "HmacSigner",
    "Signer",
    "Verifier",
]
