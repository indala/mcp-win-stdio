# `openssl` (OpenSSL CLI)

> Optional TLS certificate CLI used by `mws tunnel` to generate 90-day self-signed HTTPS certificates (falls back to Python `cryptography` when absent).

## Application Metadata

| Property | Details |
| :--- | :--- |
| **Category** | Security & TLS CLI |
| **Platform** | Windows / macOS / Linux |
| **Install / Prerequisite** | Optional — `openssl` on `PATH` (bundled with Git for Windows, or install via OS package manager) |
| **Used By (`mcp-win-stdio`)** | `src/mcp_win_stdio/core/tunnel.py`, `src/mcp_win_stdio/cli.py` |

## Commands & Flags Used

| Command / Flag | Attributes & Description |
| :--- | :--- |
| `openssl req -x509 ... -addext subjectAltName=...` | Generates a 90-day self-signed X.509 cert and private key stored in `~/.mcp-win-stdio/certs/`. |


## Full CLI Reference

### `openssl version` & `openssl help`

Snapshot from Git for Windows OpenSSL: `OpenSSL 4.1.0 23 Oct 2026 (Library: OpenSSL 4.1.0 23 Oct 2026)`

```text
openssl.exe : help:
At line:7 char:18
+         $text = (& $cmd @argsList 2>&1 | Out-String)
+                  ~~~~~~~~~~~~~~~~~~~~~
    + CategoryInfo          : NotSpecified: (help::String) [], RemoteException
    + FullyQualifiedErrorId : NativeCommandError
 

Standard commands
asn1parse         ca                ciphers           cmp               
cms               configutl         crl               crl2pkcs7         
dgst              dhparam           dsa               dsaparam          
ec                ech               ecparam           enc               
errstr            fipsinstall       gendsa            genpkey           
genrsa            help              info              kdf               
list              mac               nseq              ocsp              
passwd            pkcs12            pkcs7             pkcs8             
pkey              pkeyparam         pkeyutl           prime             
rand              rehash            req               rsa               
rsautl            s_client          s_server          s_time            
sess_id           skeyutl           smime             speed             
spkac             srp               storeutl          ts                
verify            version           x509              

Message Digest commands (see the `dgst' command for more details)
blake2b512        blake2s256        md4               md5               
mdc2              rmd160            sha1              sha224            
sha256            sha3-224          sha3-256          sha3-384          
sha3-512          sha384            sha512            sha512-224        
sha512-256        shake128          shake256          sm3               

Cipher commands (see the `enc' command for more details)
aes-128-cbc       aes-128-ecb       aes-192-cbc       aes-192-ecb       
aes-256-cbc       aes-256-ecb       aria-128-cbc      aria-128-cfb      
aria-128-cfb1     aria-128-cfb8     aria-128-ctr      aria-128-ecb      
aria-128-ofb      aria-192-cbc      aria-192-cfb      aria-192-cfb1     
aria-192-cfb8     aria-192-ctr      aria-192-ecb      aria-192-ofb      
aria-256-cbc      aria-256-cfb      aria-256-cfb1     aria-256-cfb8     
aria-256-ctr      aria-256-ecb      aria-256-ofb      base64            
bf                bf-cbc            bf-cfb            bf-ecb            
bf-ofb            camellia-128-cbc  camellia-128-ecb  camellia-192-cbc  
camellia-192-ecb  camellia-256-cbc  camellia-256-ecb  cast              
cast-cbc          cast5-cbc         cast5-cfb         cast5-ecb         
cast5-ofb         des               des-cbc           des-cfb           
des-ecb           des-ede           des-ede-cbc       des-ede-cfb       
des-ede-ofb       des-ede3          des-ede3-cbc      des-ede3-cfb      
des-ede3-ofb      des-ofb           des3              desx              
idea              idea-cbc          idea-cfb          idea-ecb          
idea-ofb          rc2               rc2-40-cbc        rc2-64-cbc        
rc2-cbc           rc2-cfb           rc2-ecb           rc2-ofb           
rc4               rc4-40            seed              seed-cbc          
seed-cfb          seed-ecb          seed-ofb          sm4-cbc           
sm4-cfb           sm4-ctr           sm4-ecb           sm4-ofb
```
