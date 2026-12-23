# `qrcode` (>=7.4.2; API snapshot inspected on `8.3.1`)

> Terminal QR code generator used by `mws` CLI to render tunnel/pairing URLs.

## Package Metadata

| Property | Details |
| :--- | :--- |
| **Category** | Third-Party Runtime |
| **Version Constraint** | `>=7.4.2` (installed snapshot: `8.3.1`) |
| **Declared / Referenced In** | `pyproject.toml` (`mcp-win-stdio`) |
| **Repo Imports (1)** | `import qrcode (src/mcp_win_stdio/cli.py)` |

## Symbols Used Directly in `mcp-win-stdio`

| Function Name / Variable | Attributes & Description |
| :--- | :--- |
| `qrcode.QRCode` | `class` · Init: `(version=None, error_correction=0, box_size=10, border=4, image_factory: 'type[GenericImage] \| None' = None, mask_pattern=None)`<br>Abstract base class for generic types.<br>**Used in:** `src/mcp_win_stdio/cli.py` |
| `qrcode.constants.ERROR_CORRECT_M` | `variable` · Type: `int`<br>int([x]) -> integer<br>**Used in:** `src/mcp_win_stdio/cli.py` |

## Key Public Functions, Classes & Variables

### `qrcode`

| Function Name / Variable | Attributes & Description |
| :--- | :--- |
| **`class QRCode`** | `class` · Init: `(version=None, error_correction=0, box_size=10, border=4, image_factory: 'type[GenericImage] \| None' = None, mask_pattern=None)`<br>Abstract base class for generic types. |
| `make()` | `function` · Params: `(data=None, **kwargs)` |

### `qrcode.constants`

| Function Name / Variable | Attributes & Description |
| :--- | :--- |
| `ERROR_CORRECT_L` | `variable` · Type: `int`<br>int([x]) -> integer |
| `ERROR_CORRECT_M` | `variable` · Type: `int`<br>int([x]) -> integer |
| `ERROR_CORRECT_Q` | `variable` · Type: `int`<br>int([x]) -> integer |
| `ERROR_CORRECT_H` | `variable` · Type: `int`<br>int([x]) -> integer |
