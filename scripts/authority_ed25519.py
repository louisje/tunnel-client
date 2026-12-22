"""Ed25519 EVP operations using the host OpenSSL 1.1.1 or 3.x library."""
import ctypes as c
import ctypes.util
from pathlib import Path

lib = c.CDLL(ctypes.util.find_library('crypto'))


def bind(name, result, *args):
    f = getattr(lib, name)
    f.restype, f.argtypes = result, args
    return f


ptr, size, integer = c.c_void_p, c.c_size_t, c.c_int
bio_new = bind('BIO_new_mem_buf', ptr, ptr, integer)
bio_free = bind('BIO_free', integer, ptr)
read_key = bind('PEM_read_bio_PrivateKey', ptr, ptr, ptr, ptr, ptr)
nid = bind('OBJ_sn2nid', integer, c.c_char_p)(b'ED25519')
raw_public = bind('EVP_PKEY_new_raw_public_key', ptr, integer, ptr, ptr, size)
key_free = bind('EVP_PKEY_free', None, ptr)
ctx_new = bind('EVP_MD_CTX_new', ptr)
ctx_free = bind('EVP_MD_CTX_free', None, ptr)
sign_init = bind('EVP_DigestSignInit', integer, ptr, ptr, ptr, ptr, ptr)
verify_init = bind('EVP_DigestVerifyInit', integer, ptr, ptr, ptr, ptr, ptr)
sign_op = bind('EVP_DigestSign', integer, ptr, ptr, c.POINTER(size), ptr, size)
verify_op = bind('EVP_DigestVerify', integer, ptr, ptr, size, ptr, size)


def sign(path, raw):
    pem = Path(path).read_bytes()
    bio = bio_new(pem, len(pem))
    if not bio:
        raise ValueError('invalid key BIO')
    try:
        key = read_key(bio, None, None, None)
    finally:
        bio_free(bio)
    if not key:
        raise ValueError('invalid private key')
    ctx = ctx_new()
    try:
        length = size(64)
        out = c.create_string_buffer(64)
        if (not ctx or sign_init(ctx, None, None, None, key) != 1
                or sign_op(ctx, out, c.byref(length), raw, len(raw)) != 1 or length.value != 64):
            raise ValueError('Ed25519 signing failed')
        return out.raw
    finally:
        if ctx:
            ctx_free(ctx)
        key_free(key)


def verify(public, raw, signature):
    if len(public) != 32 or len(signature) != 64 or not nid:
        raise ValueError('invalid authority signature')
    key = raw_public(nid, None, public, len(public))
    if not key:
        raise ValueError('invalid public key')
    ctx = ctx_new()
    try:
        if (not ctx or verify_init(ctx, None, None, None, key) != 1
                or verify_op(ctx, signature, len(signature), raw, len(raw)) != 1):
            raise ValueError('authority signature rejected')
    finally:
        if ctx:
            ctx_free(ctx)
        key_free(key)
