# `PyJWT` (>=2.8.0; API snapshot inspected on `2.15.1`)

> JSON Web Token (`jwt`) decoding, header inspection, and JWK algorithm verification (`RS*`, `ES*`, `EdDSA`) for tunnel CIMD client authentication.

## Package Metadata

| Property | Details |
| :--- | :--- |
| **Category** | Third-Party Runtime |
| **Version Constraint** | `>=2.8.0` (installed snapshot: `2.15.1`) |
| **Declared / Referenced In** | `pyproject.toml` (`mcp-win-stdio`) |
| **Repo Imports (2)** | `import jwt (src/mcp_win_stdio/core/tunnel_auth/cimd.py)`; `from jwt.algorithms import ECAlgorithm, OKPAlgorithm, RSAAlgorithm (src/mcp_win_stdio/core/tunnel_auth/cimd.py)` |

## Symbols Used Directly in `mcp-win-stdio`

| Function Name / Variable | Attributes & Description |
| :--- | :--- |
| `jwt.decode` | `function` · Params: `(jwt: 'str \| bytes', key: 'AllowedPublicKeys \| PyJWK \| str \| bytes' = '', algorithms: 'Sequence[str] \| None' = None, options: 'Options \| None' = None, verify: 'bool \| None' = None, detached_payload: 'bytes \| N...`<br>Verify the ``jwt`` token signature and return the token claims.<br>**Used in:** `src/mcp_win_stdio/core/tunnel_auth/cimd.py` |
| `jwt.get_unverified_header` | `function` · Params: `(jwt: 'str \| bytes') -> 'dict[str, Any]'`<br>Returns back the JWT header parameters as a `dict`<br>**Used in:** `src/mcp_win_stdio/core/tunnel_auth/cimd.py` |
| `jwt.algorithms.ECAlgorithm` | `class` · Init: `(hash_alg: 'type[hashes.HashAlgorithm]', expected_curve: 'type[EllipticCurve] \| None' = None) -> 'None'`<br>Performs signing and verification operations using<br>**Used in:** `src/mcp_win_stdio/core/tunnel_auth/cimd.py` |
| `jwt.algorithms.OKPAlgorithm` | `class` · Init: `(**kwargs: 'Any') -> 'None'`<br>Performs signing and verification operations using EdDSA<br>**Used in:** `src/mcp_win_stdio/core/tunnel_auth/cimd.py` |
| `jwt.algorithms.RSAAlgorithm` | `class` · Init: `(hash_alg: 'type[hashes.HashAlgorithm]') -> 'None'`<br>Performs signing and verification operations using<br>**Used in:** `src/mcp_win_stdio/core/tunnel_auth/cimd.py` |

## Key Public Functions, Classes & Variables

### `jwt`

| Function Name / Variable | Attributes & Description |
| :--- | :--- |
| `decode()` | `function` · Params: `(jwt: 'str \| bytes', key: 'AllowedPublicKeys \| PyJWK \| str \| bytes' = '', algorithms: 'Sequence[str] \| None' = None, options: 'Options \| None' = None, verify: 'bool \| None' = None, detached_payload: 'bytes \| N...`<br>Verify the ``jwt`` token signature and return the token claims. |
| `encode()` | `function` · Params: `(payload: 'dict[str, Any]', key: 'AllowedPrivateKeyTypes', algorithm: 'str \| None' = <object object at 0x000001C57AC41610>, headers: 'dict[str, Any] \| None' = None, json_encoder: 'type[json.JSONEncoder] \| None' = N...`<br>Encode the ``payload`` as JSON Web Token. |
| `get_unverified_header()` | `function` · Params: `(jwt: 'str \| bytes') -> 'dict[str, Any]'`<br>Returns back the JWT header parameters as a `dict` |
| **`class InvalidTokenError`** | `class`<br>Base exception when ``decode()`` fails on a token |
| **`class ExpiredSignatureError`** | `class`<br>Raised when a token's ``exp`` claim indicates that it has expired |
| **`class InvalidAudienceError`** | `class`<br>Raised when a token's ``aud`` claim does not match one of the expected |
| **`class InvalidIssuerError`** | `class`<br>Raised when a token's ``iss`` claim does not match the expected issuer |
| **`class InvalidSignatureError`** | `class`<br>Raised when a token's signature doesn't match the one provided as part of |
| **`class DecodeError`** | `class`<br>Raised when a token cannot be decoded because it failed validation |
| **`class PyJWKClient`** | `class` · Init: `(uri: 'str', cache_keys: 'bool' = False, max_cached_keys: 'int' = 16, cache_jwk_set: 'bool' = True, lifespan: 'float' = 300, headers: 'dict[str, Any] \| None' = None, timeout: 'float' = 30, ssl_context: 'SSLContext \|...` |

### `jwt.algorithms`

| Function Name / Variable | Attributes & Description |
| :--- | :--- |
| **`class ECAlgorithm`** | `class` · Init: `(hash_alg: 'type[hashes.HashAlgorithm]', expected_curve: 'type[EllipticCurve] \| None' = None) -> 'None'`<br>Performs signing and verification operations using |
| **`class OKPAlgorithm`** | `class` · Init: `(**kwargs: 'Any') -> 'None'`<br>Performs signing and verification operations using EdDSA |
| **`class RSAAlgorithm`** | `class` · Init: `(hash_alg: 'type[hashes.HashAlgorithm]') -> 'None'`<br>Performs signing and verification operations using |
