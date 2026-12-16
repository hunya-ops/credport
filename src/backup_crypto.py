"""Versioned password envelope. Use the system OpenSSL EVP implementation of AES-GCM."""
import base64
import ctypes as ffi
import hashlib
import secrets

from runtime import ConfigError


MAGIC = b'CredPort-Backup-1:'
LIMIT = 8 * 1024 * 1024
INVALID = '备份格式无效或版本不支持。'
AUTH_ERROR = '备份密码错误或文件已损坏。'


def password_bytes(password):
    if (not isinstance(password, str) or not 12 <= len(password) <= 1024 or not password.strip()
            or any(c in password for c in '\r\n\0')):
        raise ConfigError('请使用 12 至 1024 个字符的非空白备份密码。')
    return password.encode('utf-8')


def derive(password, salt):
    # The archive cannot request a larger KDF budget. N=2^17, r=8 uses about 128 MiB.
    raw = password_bytes(password)
    try:
        return hashlib.scrypt(raw, salt=salt, n=2**17, r=8, p=1, maxmem=192 * 1024 * 1024, dklen=32)
    except (AttributeError, ValueError, MemoryError):
        raise ConfigError('备份密钥派生失败，请检查系统的 scrypt 支持和可用内存。') from None


def aes_gcm(key, nonce, aad, data, tag=None):
    """One-shot AES-256-GCM. On decrypt, release output only after verifying the tag."""
    if (len(key) != 32 or len(nonce) != 12 or (tag is not None and len(tag) != 16)
            or len(data) > LIMIT or len(aad) > LIMIT):
        raise ConfigError(INVALID)
    ptr, integer = ffi.c_void_p, ffi.c_int
    length = integer()
    encrypt = tag is None
    get_tag, set_tag = 0x10, 0x11  # EVP_CTRL_AEAD_GET_TAG, EVP_CTRL_AEAD_SET_TAG

    def bind(name, result, *args):
        fn = getattr(lib, name)
        fn.argtypes, fn.restype = args, result
        return fn

    try:
        lib = ffi.CDLL('libcrypto.so.3')
        new = bind('EVP_CIPHER_CTX_new', ptr)
        free = bind('EVP_CIPHER_CTX_free', None, ptr)
        cipher = bind('EVP_aes_256_gcm', ptr)
        init = bind('EVP_CipherInit_ex', integer, ptr, ptr, ptr, ptr, ptr, integer)
        update = bind('EVP_CipherUpdate', integer, ptr, ptr, ffi.POINTER(integer), ptr, integer)
        final = bind('EVP_CipherFinal_ex', integer, ptr, ptr, ffi.POINTER(integer))
        control = bind('EVP_CIPHER_CTX_ctrl', integer, ptr, integer, integer, ptr)
    except (AttributeError, OSError):
        raise ConfigError('加密备份需要系统 OpenSSL 3 的 libcrypto。') from None

    def require(ok):
        if not ok:
            raise ConfigError('OpenSSL 加密备份操作失败。')

    output = ffi.create_string_buffer(len(data) + 16)
    auth = ffi.create_string_buffer(16) if encrypt else ffi.create_string_buffer(tag, 16)
    ctx = new()
    require(ctx)
    try:
        require(init(ctx, cipher(), None, key, nonce, int(encrypt)) == 1)
        require(update(ctx, None, ffi.byref(length), aad, len(aad)) == 1)
        require(update(ctx, output, ffi.byref(length), data, len(data)) == 1)
        require(length.value == len(data))
        if not encrypt:
            require(control(ctx, set_tag, 16, auth) == 1)
        if final(ctx, ffi.byref(output, len(data)), ffi.byref(length)) != 1:
            raise ConfigError(AUTH_ERROR)
        require(length.value == 0)
        if encrypt:
            require(control(ctx, get_tag, 16, auth) == 1)
            return output[:len(data)] + auth.raw
        return output[:len(data)]
    finally:
        free(ctx)
        ffi.memset(output, 0, len(output))


def seal(data, password):
    if len(MAGIC) + 4 * ((len(data) + 44 + 2) // 3) > LIMIT:
        raise ConfigError('备份超过 8 MiB，请按服务分开备份。')
    salt, nonce = secrets.token_bytes(16), secrets.token_bytes(12)
    header = salt + nonce
    encrypted = aes_gcm(derive(password, salt), nonce, MAGIC + header, data)
    return MAGIC + base64.b64encode(header + encrypted)


def unseal(archive, password):
    if len(archive) > LIMIT or not archive.startswith(MAGIC):
        raise ConfigError(INVALID)
    body = archive[len(MAGIC):]
    try:
        raw = base64.b64decode(body, validate=True)
    except ValueError:
        raise ConfigError(INVALID) from None
    if len(raw) <= 44 or base64.b64encode(raw) != body:
        raise ConfigError(INVALID)
    key = derive(password, raw[:16])
    return aes_gcm(key, raw[16:28], MAGIC + raw[:28], raw[28:-16], raw[-16:])
