// SPDX-License-Identifier: MIT
// Wire protocol between the Android OpenXR runtime (guest) and the PC helper
// (host). Both sides are little-endian LP64, so plain structs travel as bytes;
// pointers inside them are never sent as pointers, and handles are host ids.
#pragma once
#include <errno.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/uio.h>
#include <unistd.h>

#define LXR_PROTOCOL 1
#define LXR_MAX_FDS 8
#define LXR_MAX_MESSAGE (16u << 20)
#define LXR_SOCKET "/data/lepton_vr/bridge.sock"

enum LxrOp : int32_t {
    OP_HELLO = 1, OP_CHANNEL, OP_ENUM_EXTENSIONS, OP_CREATE_INSTANCE, OP_DESTROY_INSTANCE,
    OP_INSTANCE_PROPERTIES, OP_POLL_EVENT, OP_GET_SYSTEM, OP_SYSTEM_PROPERTIES, OP_ENUM_BLEND_MODES,
    OP_VK_REQUIREMENTS, OP_CREATE_SESSION, OP_DESTROY_SESSION, OP_BEGIN_SESSION, OP_END_SESSION,
    OP_REQUEST_EXIT, OP_ENUM_REFERENCE_SPACES, OP_CREATE_REFERENCE_SPACE, OP_SPACE_BOUNDS,
    OP_CREATE_ACTION_SPACE, OP_LOCATE_SPACES, OP_DESTROY_SPACE, OP_ENUM_VIEW_CONFIGS,
    OP_VIEW_CONFIG_PROPERTIES, OP_ENUM_VIEW_CONFIG_VIEWS, OP_ENUM_FORMATS, OP_CREATE_SWAPCHAIN,
    OP_ATTACH_BUFFERS, OP_DESTROY_SWAPCHAIN, OP_ACQUIRE_IMAGE, OP_WAIT_IMAGE, OP_RELEASE_IMAGE,
    OP_WAIT_FRAME, OP_BEGIN_FRAME, OP_END_FRAME, OP_LOCATE_VIEWS, OP_STRING_TO_PATH,
    OP_PATH_TO_STRING, OP_CREATE_ACTION_SET, OP_DESTROY_ACTION_SET, OP_CREATE_ACTION,
    OP_DESTROY_ACTION, OP_SUGGEST_BINDINGS, OP_ATTACH_ACTION_SETS, OP_CURRENT_PROFILE,
    OP_ACTION_STATE, OP_SYNC_ACTIONS, OP_BOUND_SOURCES, OP_SOURCE_NAME, OP_APPLY_HAPTIC,
    OP_STOP_HAPTIC, OP_VISIBILITY_MASK, OP_CONVERT_TIME, OP_ENUM_REFRESH_RATES, OP_GET_REFRESH_RATE,
    OP_REQUEST_REFRESH_RATE, OP_CREATE_HAND_TRACKER, OP_DESTROY_HAND_TRACKER, OP_LOCATE_HAND,
};

struct LxrHeader { uint32_t size; int32_t code; };  // code: op (request) or XrResult (reply)

struct LxrBuf {
    uint8_t* p = nullptr;
    size_t n = 0, cap = 0, at = 0;
    bool bad = false;
    int fds[LXR_MAX_FDS];
    int nfd = 0;

    LxrBuf() = default;
    LxrBuf(const LxrBuf&) = delete;
    LxrBuf& operator=(const LxrBuf&) = delete;
    ~LxrBuf() { closeFds(); free(p); }
    void closeFds() { for (int i = 0; i < nfd; i++) if (fds[i] >= 0) close(fds[i]); nfd = 0; }
    bool reserve(size_t want) {
        if (want <= cap) return true;
        size_t c = cap ? cap : 512;
        while (c < want) c *= 2;
        void* q = realloc(p, c);
        if (!q) { bad = true; return false; }
        p = (uint8_t*)q; cap = c;
        return true;
    }
    void bytes(const void* d, size_t len) {
        if (len && reserve(n + len)) { memcpy(p + n, d, len); n += len; }
    }
    template <class T> void put(const T& v) { bytes(&v, sizeof v); }
    void str(const char* s) { uint32_t l = s ? (uint32_t)strlen(s) : 0; put(l); bytes(s, l); }
    const uint8_t* take(size_t len) {
        if (bad || len > n - at) { bad = true; return nullptr; }
        const uint8_t* r = p + at; at += len;
        return r;
    }
    template <class T> T get() {
        T v; memset((void*)&v, 0, sizeof v);
        if (const uint8_t* s = take(sizeof v)) memcpy((void*)&v, s, sizeof v);
        return v;
    }
    // Element counts are checked against what is left, before anything is allocated.
    uint32_t count(size_t elem) {
        uint32_t c = get<uint32_t>();
        if (bad || c > (n - at) / (elem ? elem : 1)) { bad = true; return 0; }
        return c;
    }
    bool text(char* out, size_t size) {
        uint32_t l = count(1);
        const uint8_t* s = take(l);
        if (bad || l >= size) { bad = true; if (size) out[0] = 0; return false; }
        memcpy(out, s, l); out[l] = 0;
        return true;
    }
    int takeFd(int i) { if (i >= nfd) return -1; int f = fds[i]; fds[i] = -1; return f; }
};

static inline bool lxrSend(int s, int32_t code, const LxrBuf& b, const int* fds = nullptr, int nfd = 0) {
    if (b.bad) return false;
    LxrHeader h{(uint32_t)b.n, code};
    alignas(cmsghdr) char ctl[CMSG_SPACE(sizeof(int) * LXR_MAX_FDS)];
    iovec v[2] = {{&h, sizeof h}, {b.p, b.n}};
    msghdr m{};
    m.msg_iov = v; m.msg_iovlen = b.n ? 2 : 1;
    if (nfd) {
        memset(ctl, 0, sizeof ctl);
        m.msg_control = ctl; m.msg_controllen = CMSG_SPACE(sizeof(int) * nfd);
        cmsghdr* c = CMSG_FIRSTHDR(&m);
        c->cmsg_level = SOL_SOCKET; c->cmsg_type = SCM_RIGHTS; c->cmsg_len = CMSG_LEN(sizeof(int) * nfd);
        memcpy(CMSG_DATA(c), fds, sizeof(int) * nfd);
    }
    size_t left = sizeof h + b.n;
    while (left) {
        ssize_t w = sendmsg(s, &m, MSG_NOSIGNAL);
        if (w < 0) { if (errno == EINTR) continue; return false; }
        left -= w;
        m.msg_control = nullptr; m.msg_controllen = 0;
        while (w && m.msg_iovlen) {
            size_t k = (size_t)w < m.msg_iov->iov_len ? (size_t)w : m.msg_iov->iov_len;
            m.msg_iov->iov_base = (char*)m.msg_iov->iov_base + k; m.msg_iov->iov_len -= k; w -= k;
            if (!m.msg_iov->iov_len) { m.msg_iov++; m.msg_iovlen--; }
        }
    }
    return true;
}

static inline bool lxrRecv(int s, int32_t* code, LxrBuf& b) {
    LxrHeader h;
    size_t got = 0;
    b.n = b.at = 0; b.bad = false; b.closeFds();
    while (got < sizeof h) {
        alignas(cmsghdr) char ctl[CMSG_SPACE(sizeof(int) * LXR_MAX_FDS)];
        iovec v{(char*)&h + got, sizeof h - got};
        msghdr m{};
        m.msg_iov = &v; m.msg_iovlen = 1; m.msg_control = ctl; m.msg_controllen = sizeof ctl;
        ssize_t r = recvmsg(s, &m, MSG_CMSG_CLOEXEC);
        if (r < 0 && errno == EINTR) continue;
        if (r <= 0) return false;
        for (cmsghdr* c = CMSG_FIRSTHDR(&m); c; c = CMSG_NXTHDR(&m, c))
            if (c->cmsg_level == SOL_SOCKET && c->cmsg_type == SCM_RIGHTS)
                for (size_t i = 0; i < (c->cmsg_len - CMSG_LEN(0)) / sizeof(int); i++) {
                    int f; memcpy(&f, CMSG_DATA(c) + i * sizeof(int), sizeof f);
                    if (b.nfd < LXR_MAX_FDS) b.fds[b.nfd++] = f; else close(f);
                }
        got += r;
    }
    if (h.size > LXR_MAX_MESSAGE || !b.reserve(h.size)) return false;
    while (b.n < h.size) {
        ssize_t r = recv(s, b.p + b.n, h.size - b.n, 0);
        if (r < 0 && errno == EINTR) continue;
        if (r <= 0) return false;
        b.n += r;
    }
    *code = h.code;
    return true;
}

// Colour formats the bridge copies, with bytes per texel (VkFormat values).
static inline uint32_t lxrTexelSize(int64_t f) {
    switch (f) {
        case 9: case 15: return 1;                                             // R8
        case 16: case 22: case 70: case 76: return 2;                          // RG8, R16
        case 37: case 43: case 44: case 50: case 58: case 64: case 77: case 83:
        case 100: case 122: case 123: return 4;                                // RGBA8, BGRA8, 10-bit, RG16, R32F, RG11B10F
        case 91: case 97: case 103: return 8;                                  // RGBA16, RG32F
        case 109: return 16;                                                   // RGBA32F
        default: return 0;
    }
}
static inline uint64_t lxrMipOffset(uint32_t w, uint32_t h, uint32_t layers, uint32_t texel, uint32_t mip) {
    uint64_t o = 0;
    for (uint32_t i = 0; i < mip; i++) {
        uint64_t mw = w >> i ? w >> i : 1, mh = h >> i ? h >> i : 1;
        o += (mw * mh * layers * texel + 63) & ~63ull;
    }
    return o;
}
