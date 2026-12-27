// SPDX-License-Identifier: MIT
// Lepton's Android OpenXR runtime. The app's own OpenXR loader loads this
// library; every call goes to the PC helper (../host/bridge.cc), which speaks to
// the PC's OpenXR runtime (SteamVR).
//
// Images: the app renders into ordinary VkImages made here on its own device.
// When it releases one, its contents are copied into a DMA-BUF buffer shared
// with the helper, which copies them into the matching SteamVR image. A buffer
// (not a shared image) works for texture arrays and every colour format, and
// needs no agreement on tiling between two different Mesa builds.
#include <android/log.h>
#include <dlfcn.h>
#include <pthread.h>
#include <stdio.h>
#include <sys/un.h>
#include <time.h>

#include <vulkan/vulkan.h>
#define XR_USE_GRAPHICS_API_VULKAN
#define XR_USE_TIMESPEC
#include <openxr/openxr.h>
#include <openxr/openxr_platform.h>
#include <openxr/openxr_loader_negotiation.h>
#include <openxr/openxr_reflection.h>

#include "../protocol.h"

#define LOG(...) __android_log_print(ANDROID_LOG_INFO, "LeptonXR", __VA_ARGS__)
#define ERR(...) __android_log_print(ANDROID_LOG_ERROR, "LeptonXR", __VA_ARGS__)
#define CHECK(x) do { XrResult r_ = (x); if (XR_FAILED(r_)) return r_; } while (0)
#define MAX_IMAGES 8

template <class H> static inline uint64_t ID(H h) { return (uint64_t)h; }

// ---------------------------------------------------------------- transport

static pthread_mutex_t gLock = PTHREAD_MUTEX_INITIALIZER;
static int gControl = -1;
static pthread_key_t gKey;
static pthread_once_t gOnce = PTHREAD_ONCE_INIT;

static void initKey() {
    pthread_key_create(&gKey, [](void* v) { close((int)(intptr_t)v - 1); });
}

static int connectControl() {  // gLock held
    if (gControl >= 0) return gControl;
    const char* path = getenv("LEPTON_XR_SOCKET");
    sockaddr_un a{};
    a.sun_family = AF_UNIX;
    snprintf(a.sun_path, sizeof a.sun_path, "%s", path && *path ? path : LXR_SOCKET);
    int s = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (s < 0 || connect(s, (sockaddr*)&a, sizeof a)) {
        ERR("cannot reach the VR helper at %s: %s", a.sun_path, strerror(errno));
        if (s >= 0) close(s);
        return -1;
    }
    LxrBuf q, r;
    int32_t code = -1;
    q.put<uint32_t>(LXR_PROTOCOL);
    if (!lxrSend(s, OP_HELLO, q) || !lxrRecv(s, &code, r) || code != 0) {
        ERR("the VR helper refused the connection (%d)", code);
        close(s);
        return -1;
    }
    return gControl = s;
}

// Each thread has its own channel, so a blocking xrWaitFrame holds up nobody.
static int channel() {
    pthread_once(&gOnce, initKey);
    if (void* v = pthread_getspecific(gKey)) return (int)(intptr_t)v - 1;
    int pair[2] = {-1, -1};
    pthread_mutex_lock(&gLock);
    int c = connectControl();
    bool ok = c >= 0 && !socketpair(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0, pair);
    if (ok) { LxrBuf q; ok = lxrSend(c, OP_CHANNEL, q, &pair[1], 1); }
    pthread_mutex_unlock(&gLock);
    if (pair[1] >= 0) close(pair[1]);
    if (!ok) { if (pair[0] >= 0) close(pair[0]); return -1; }
    pthread_setspecific(gKey, (void*)(intptr_t)(pair[0] + 1));
    return pair[0];
}

static XrResult call(LxrOp op, LxrBuf& q, LxrBuf& r, const int* fds = nullptr, int nfd = 0) {
    int s = channel();
    int32_t code;
    if (s < 0) return XR_ERROR_RUNTIME_UNAVAILABLE;
    if (!lxrSend(s, op, q, fds, nfd) || !lxrRecv(s, &code, r)) {
        ERR("lost the VR helper during call %d", op);
        return XR_ERROR_INSTANCE_LOST;
    }
    return (XrResult)code;
}
static XrResult call1(LxrOp op, uint64_t id) { LxrBuf q, r; q.put(id); return call(op, q, r); }

// Two-call idiom over a reply holding "count, elements".
template <class T> static XrResult fill(LxrBuf& r, uint32_t cap, uint32_t* count, T* out) {
    uint32_t n = r.count(sizeof(T));
    if (r.bad) return XR_ERROR_RUNTIME_FAILURE;
    if (!count) return XR_ERROR_VALIDATION_FAILURE;
    *count = n;
    if (!cap) return XR_SUCCESS;
    if (cap < n) return XR_ERROR_SIZE_INSUFFICIENT;
    memcpy((void*)out, r.take(n * sizeof(T)), n * sizeof(T));
    return XR_SUCCESS;
}
static XrResult fillText(LxrBuf& r, uint32_t cap, uint32_t* count, char* out) {
    uint32_t n = r.count(1);
    if (r.bad || !count) return XR_ERROR_RUNTIME_FAILURE;
    *count = n + 1;
    if (!cap) return XR_SUCCESS;
    if (cap < n + 1) return XR_ERROR_SIZE_INSUFFICIENT;
    memcpy(out, r.take(n), n); out[n] = 0;
    return XR_SUCCESS;
}
static void* findNext(const void* next, XrStructureType t) {
    for (auto* b = (XrBaseOutStructure*)next; b; b = b->next) if (b->type == t) return b;
    return nullptr;
}

// ---------------------------------------------------------------- instance

struct LocalExt { const char* name; uint32_t version; };
static const LocalExt kLocal[] = {  // answered here, unknown to the PC runtime
    {XR_KHR_VULKAN_ENABLE_EXTENSION_NAME, XR_KHR_vulkan_enable_SPEC_VERSION},
    {XR_KHR_VULKAN_ENABLE2_EXTENSION_NAME, XR_KHR_vulkan_enable2_SPEC_VERSION},
    {"XR_KHR_android_create_instance", 3},
    {"XR_KHR_android_thread_settings", 6},
    {XR_EXT_PERFORMANCE_SETTINGS_EXTENSION_NAME, XR_EXT_performance_settings_SPEC_VERSION},
};
#define COUNT(a) (uint32_t)(sizeof(a) / sizeof(*(a)))

static XrResult XRAPI_CALL EnumerateInstanceExtensionProperties(const char* layer, uint32_t cap, uint32_t* count,
                                                                XrExtensionProperties* out) {
    if (layer) return XR_ERROR_API_LAYER_NOT_PRESENT;
    LxrBuf q, r;
    CHECK(call(OP_ENUM_EXTENSIONS, q, r));
    uint32_t n = r.count(sizeof(XrExtensionProperties));
    *count = n + COUNT(kLocal);
    if (!cap) return XR_SUCCESS;
    if (cap < *count) return XR_ERROR_SIZE_INSUFFICIENT;
    for (uint32_t i = 0; i < n; i++) {
        auto e = r.get<XrExtensionProperties>();
        memcpy(out[i].extensionName, e.extensionName, sizeof e.extensionName);
        out[i].extensionVersion = e.extensionVersion;
    }
    for (uint32_t i = 0; i < COUNT(kLocal); i++) {
        snprintf(out[n + i].extensionName, sizeof out->extensionName, "%s", kLocal[i].name);
        out[n + i].extensionVersion = kLocal[i].version;
    }
    return r.bad ? XR_ERROR_RUNTIME_FAILURE : XR_SUCCESS;
}
static XrResult XRAPI_CALL EnumerateApiLayerProperties(uint32_t, uint32_t* count, XrApiLayerProperties*) {
    *count = 0;
    return XR_SUCCESS;
}
static XrResult XRAPI_CALL InitializeLoaderKHR(const XrLoaderInitInfoBaseHeaderKHR*) { return XR_SUCCESS; }

static XrResult XRAPI_CALL CreateInstance(const XrInstanceCreateInfo* ci, XrInstance* out) {
    LxrBuf q, r;
    q.put(ci->applicationInfo);
    uint32_t n = 0;
    size_t at = q.n;
    q.put(n);
    for (uint32_t i = 0; i < ci->enabledExtensionCount; i++) {
        bool local = false;
        for (auto& l : kLocal) local |= !strcmp(l.name, ci->enabledExtensionNames[i]);
        LOG("extension requested: %s", ci->enabledExtensionNames[i]);
        if (!local) { q.str(ci->enabledExtensionNames[i]); n++; }
    }
    if (q.bad) return XR_ERROR_OUT_OF_MEMORY;
    memcpy(q.p + at, &n, sizeof n);
    XrResult res = call(OP_CREATE_INSTANCE, q, r);
    LOG("instance for \"%s\" (engine \"%s\", OpenXR %u.%u): %d", ci->applicationInfo.applicationName,
        ci->applicationInfo.engineName, XR_VERSION_MAJOR(ci->applicationInfo.apiVersion),
        XR_VERSION_MINOR(ci->applicationInfo.apiVersion), res);
    if (XR_SUCCEEDED(res)) *out = (XrInstance)r.get<uint64_t>();
    return res;
}
static XrResult XRAPI_CALL DestroyInstance(XrInstance i) { return call1(OP_DESTROY_INSTANCE, ID(i)); }
static XrResult XRAPI_CALL GetInstanceProperties(XrInstance, XrInstanceProperties* p) {
    LxrBuf q, r;
    CHECK(call(OP_INSTANCE_PROPERTIES, q, r));
    auto v = r.get<XrInstanceProperties>();
    p->runtimeVersion = v.runtimeVersion;
    memcpy(p->runtimeName, v.runtimeName, sizeof v.runtimeName);
    return XR_SUCCESS;
}
static XrResult XRAPI_CALL PollEvent(XrInstance, XrEventDataBuffer* e) {
    LxrBuf q, r;
    XrResult res = call(OP_POLL_EVENT, q, r);
    if (res != XR_SUCCESS) return res;
    const uint8_t* d = r.take(sizeof *e);
    if (!d) return XR_ERROR_RUNTIME_FAILURE;
    memcpy((void*)e, d, sizeof *e);
    e->next = nullptr;
    if (e->type == XR_TYPE_EVENT_DATA_SESSION_STATE_CHANGED)
        LOG("session state %d", ((XrEventDataSessionStateChanged*)e)->state);
    return XR_SUCCESS;
}
static XrResult XRAPI_CALL ResultToString(XrInstance, XrResult v, char out[XR_MAX_RESULT_STRING_SIZE]) {
    switch (v) {
#define C(n, x) case x: snprintf(out, XR_MAX_RESULT_STRING_SIZE, "%s", #n); break;
        XR_LIST_ENUM_XrResult(C)
#undef C
        default: snprintf(out, XR_MAX_RESULT_STRING_SIZE, "XR_UNKNOWN_%s_%d", v < 0 ? "FAILURE" : "SUCCESS", v);
    }
    return XR_SUCCESS;
}
static XrResult XRAPI_CALL StructureTypeToString(XrInstance, XrStructureType v, char out[XR_MAX_STRUCTURE_NAME_SIZE]) {
    snprintf(out, XR_MAX_STRUCTURE_NAME_SIZE, "XR_UNKNOWN_STRUCTURE_TYPE_%d", v);
    return XR_SUCCESS;
}
static XrResult XRAPI_CALL GetSystem(XrInstance, const XrSystemGetInfo* i, XrSystemId* id) {
    LxrBuf q, r;
    q.put(i->formFactor);
    CHECK(call(OP_GET_SYSTEM, q, r));
    *id = r.get<XrSystemId>();
    return XR_SUCCESS;
}
struct BoolProperty { XrStructureType type; void* next; XrBool32 supported; };
static bool isBoolProperty(XrStructureType t) {
    return t == XR_TYPE_SYSTEM_HAND_TRACKING_PROPERTIES_EXT || t == XR_TYPE_SYSTEM_EYE_GAZE_INTERACTION_PROPERTIES_EXT ||
           t == XR_TYPE_SYSTEM_USER_PRESENCE_PROPERTIES_EXT;
}
static XrResult XRAPI_CALL GetSystemProperties(XrInstance, XrSystemId id, XrSystemProperties* p) {
    LxrBuf q, r;
    q.put(id);
    uint32_t n = 0;
    for (auto* b = (XrBaseOutStructure*)p->next; b; b = b->next) n += isBoolProperty(b->type);
    q.put(n);
    for (auto* b = (XrBaseOutStructure*)p->next; b; b = b->next) if (isBoolProperty(b->type)) q.put(b->type);
    CHECK(call(OP_SYSTEM_PROPERTIES, q, r));
    auto v = r.get<XrSystemProperties>();
    v.type = p->type; v.next = p->next;
    *p = v;
    for (auto* b = (XrBaseOutStructure*)p->next; b; b = b->next)
        if (isBoolProperty(b->type)) ((BoolProperty*)b)->supported = r.get<XrBool32>();
    return XR_SUCCESS;
}
static XrResult XRAPI_CALL EnumerateEnvironmentBlendModes(XrInstance, XrSystemId id, XrViewConfigurationType t, uint32_t cap,
                                                          uint32_t* count, XrEnvironmentBlendMode* out) {
    LxrBuf q, r;
    q.put(id); q.put(t);
    CHECK(call(OP_ENUM_BLEND_MODES, q, r));
    return fill(r, cap, count, out);
}

// ---------------------------------------------------------------- Vulkan

#define VKI(X) X(EnumeratePhysicalDevices) X(GetPhysicalDeviceProperties) X(GetPhysicalDeviceMemoryProperties) \
    X(EnumerateDeviceExtensionProperties) X(GetDeviceProcAddr) X(CreateDevice)
#define VKD(X) X(GetDeviceQueue) X(CreateImage) X(DestroyImage) X(GetImageMemoryRequirements) X(BindImageMemory) \
    X(CreateBuffer) X(DestroyBuffer) X(GetBufferMemoryRequirements) X(BindBufferMemory) X(AllocateMemory) X(FreeMemory) \
    X(CreateSemaphore) X(DestroySemaphore) X(CreateFence) X(DestroyFence) X(WaitForFences) X(ResetFences) \
    X(CreateCommandPool) X(DestroyCommandPool) X(AllocateCommandBuffers) X(FreeCommandBuffers) X(BeginCommandBuffer) X(EndCommandBuffer) \
    X(CmdPipelineBarrier) X(CmdCopyImageToBuffer) X(QueueSubmit) X(DeviceWaitIdle) X(GetMemoryFdKHR) X(GetSemaphoreFdKHR)

static struct Vk {
    PFN_vkGetInstanceProcAddr gipa;
    VkInstance inst;
    VkPhysicalDevice phys;
    VkDevice dev;
    VkQueue queue;
    VkCommandPool pool;
    VkPhysicalDeviceMemoryProperties mem;
#define X(n) PFN_vk##n n;
    VKI(X) VKD(X)
#undef X
} vk;
static pthread_mutex_t gVkLock = PTHREAD_MUTEX_INITIALIZER;  // command pool, swapchain list

static const char* const kInstanceExts[] = {"VK_KHR_get_physical_device_properties2", "VK_KHR_external_memory_capabilities",
                                            "VK_KHR_external_semaphore_capabilities"};
static const char* const kDeviceExts[] = {"VK_KHR_external_memory", "VK_KHR_external_memory_fd", "VK_EXT_external_memory_dma_buf",
                                          "VK_KHR_external_semaphore", "VK_KHR_external_semaphore_fd",
                                          "VK_KHR_get_memory_requirements2", "VK_KHR_dedicated_allocation"};

static PFN_vkGetInstanceProcAddr systemGipa() {
    static auto f = (PFN_vkGetInstanceProcAddr)dlsym(dlopen("libvulkan.so", RTLD_NOW), "vkGetInstanceProcAddr");
    return f;
}
static bool loadInstance(PFN_vkGetInstanceProcAddr gipa, VkInstance inst) {
    if (!gipa) return false;
    vk.gipa = gipa; vk.inst = inst;
#define X(n) if (!(vk.n = (PFN_vk##n)gipa(inst, "vk" #n))) { ERR("no vk" #n); return false; }
    VKI(X)
#undef X
    return true;
}

static XrResult XRAPI_CALL GetVulkanGraphicsRequirements(XrInstance, XrSystemId id, XrGraphicsRequirementsVulkanKHR* g) {
    LxrBuf q, r;
    q.put(id);
    CHECK(call(OP_VK_REQUIREMENTS, q, r));
    g->minApiVersionSupported = r.get<XrVersion>();
    g->maxApiVersionSupported = r.get<XrVersion>();
    return XR_SUCCESS;
}
static XrResult joinNames(const char* const* names, uint32_t n, uint32_t cap, uint32_t* count, char* out) {
    char all[512];
    size_t l = 0;
    for (uint32_t i = 0; i < n; i++) l += snprintf(all + l, sizeof all - l, "%s%s", i ? " " : "", names[i]);
    *count = l + 1;
    if (!cap) return XR_SUCCESS;
    if (cap < l + 1) return XR_ERROR_SIZE_INSUFFICIENT;
    memcpy(out, all, l + 1);
    return XR_SUCCESS;
}
static XrResult XRAPI_CALL GetVulkanInstanceExtensionsKHR(XrInstance, XrSystemId, uint32_t cap, uint32_t* n, char* out) {
    return joinNames(kInstanceExts, COUNT(kInstanceExts), cap, n, out);
}
static XrResult XRAPI_CALL GetVulkanDeviceExtensionsKHR(XrInstance, XrSystemId, uint32_t cap, uint32_t* n, char* out) {
    return joinNames(kDeviceExts, COUNT(kDeviceExts), cap, n, out);
}

// The app's names plus ours, where the driver has them and the app lacks them.
struct NameList {
    const char** v = nullptr;
    uint32_t n = 0;
    ~NameList() { free(v); }
    bool build(const char* const* app, uint32_t na, const char* const* add, uint32_t nadd, const VkExtensionProperties* have, uint32_t nh) {
        if (!(v = (const char**)malloc((na + nadd) * sizeof *v))) return false;
        for (uint32_t i = 0; i < na; i++) v[n++] = app[i];
        for (uint32_t i = 0; i < nadd; i++) {
            bool in = false, ok = false;
            for (uint32_t j = 0; j < na; j++) in |= !strcmp(app[j], add[i]);
            for (uint32_t j = 0; j < nh; j++) ok |= !strcmp(have[j].extensionName, add[i]);
            if (!in && ok) v[n++] = add[i];
        }
        return true;
    }
};

static XrResult XRAPI_CALL CreateVulkanInstanceKHR(XrInstance, const XrVulkanInstanceCreateInfoKHR* ci, VkInstance* out, VkResult* vr) {
    auto gipa = ci->pfnGetInstanceProcAddr;
    auto create = (PFN_vkCreateInstance)gipa(nullptr, "vkCreateInstance");
    auto enumerate = (PFN_vkEnumerateInstanceExtensionProperties)gipa(nullptr, "vkEnumerateInstanceExtensionProperties");
    if (!create || !enumerate) return XR_ERROR_RUNTIME_FAILURE;
    uint32_t nh = 0;
    enumerate(nullptr, &nh, nullptr);
    auto* have = (VkExtensionProperties*)calloc(nh + 1, sizeof(VkExtensionProperties));
    enumerate(nullptr, &nh, have);
    VkInstanceCreateInfo info = *ci->vulkanCreateInfo;
    NameList names;
    bool ok = names.build(info.ppEnabledExtensionNames, info.enabledExtensionCount, kInstanceExts, COUNT(kInstanceExts), have, nh);
    free(have);
    if (!ok) return XR_ERROR_OUT_OF_MEMORY;
    info.ppEnabledExtensionNames = names.v; info.enabledExtensionCount = names.n;
    *vr = create(&info, ci->vulkanAllocator, out);
    LOG("Vulkan instance for the app: %d", *vr);
    return XR_SUCCESS;
}

static XrResult pickDevice(PFN_vkGetInstanceProcAddr gipa, VkInstance inst, VkPhysicalDevice* out) {
    if (!loadInstance(gipa, inst)) return XR_ERROR_RUNTIME_FAILURE;
    LxrBuf q, r;
    q.put<XrSystemId>(0);
    CHECK(call(OP_VK_REQUIREMENTS, q, r));  // also names the GPU SteamVR uses
    r.get<XrVersion>(); r.get<XrVersion>();
    uint32_t vendor = r.get<uint32_t>(), device = r.get<uint32_t>();
    VkPhysicalDevice d[8];
    uint32_t n = 8;
    vk.EnumeratePhysicalDevices(inst, &n, d);
    for (uint32_t i = 0; i < n; i++) {
        VkPhysicalDeviceProperties p;
        vk.GetPhysicalDeviceProperties(d[i], &p);
        LOG("GPU %u: %s (%04x:%04x), SteamVR uses %04x:%04x", i, p.deviceName, p.vendorID, p.deviceID, vendor, device);
        if (p.vendorID == vendor && p.deviceID == device) { *out = d[i]; return XR_SUCCESS; }
    }
    ERR("Android cannot see the GPU SteamVR uses");
    return XR_ERROR_RUNTIME_FAILURE;
}
static XrResult XRAPI_CALL GetVulkanGraphicsDeviceKHR(XrInstance, XrSystemId, VkInstance inst, VkPhysicalDevice* out) {
    return pickDevice(systemGipa(), inst, out);
}
static XrResult XRAPI_CALL GetVulkanGraphicsDevice2KHR(XrInstance, const XrVulkanGraphicsDeviceGetInfoKHR* i, VkPhysicalDevice* out) {
    return pickDevice(systemGipa(), i->vulkanInstance, out);
}
static XrResult XRAPI_CALL CreateVulkanDeviceKHR(XrInstance, const XrVulkanDeviceCreateInfoKHR* ci, VkDevice* out, VkResult* vr) {
    if (!vk.inst || !loadInstance(ci->pfnGetInstanceProcAddr, vk.inst)) return XR_ERROR_RUNTIME_FAILURE;
    uint32_t nh = 0;
    vk.EnumerateDeviceExtensionProperties(ci->vulkanPhysicalDevice, nullptr, &nh, nullptr);
    auto* have = (VkExtensionProperties*)calloc(nh + 1, sizeof(VkExtensionProperties));
    vk.EnumerateDeviceExtensionProperties(ci->vulkanPhysicalDevice, nullptr, &nh, have);
    VkDeviceCreateInfo info = *ci->vulkanCreateInfo;
    NameList names;
    bool ok = names.build(info.ppEnabledExtensionNames, info.enabledExtensionCount, kDeviceExts, COUNT(kDeviceExts), have, nh);
    free(have);
    if (!ok) return XR_ERROR_OUT_OF_MEMORY;
    info.ppEnabledExtensionNames = names.v; info.enabledExtensionCount = names.n;
    *vr = vk.CreateDevice(ci->vulkanPhysicalDevice, &info, ci->vulkanAllocator, out);
    LOG("Vulkan device for the app: %d", *vr);
    return XR_SUCCESS;
}

// ---------------------------------------------------------------- session

static XrResult XRAPI_CALL CreateSession(XrInstance, const XrSessionCreateInfo* ci, XrSession* out) {
    auto* b = (const XrGraphicsBindingVulkanKHR*)findNext(ci->next, XR_TYPE_GRAPHICS_BINDING_VULKAN_KHR);
    if (!b) { ERR("only Vulkan apps are supported"); return XR_ERROR_GRAPHICS_DEVICE_INVALID; }
    if (!loadInstance(vk.inst == b->instance && vk.gipa ? vk.gipa : systemGipa(), b->instance)) return XR_ERROR_GRAPHICS_DEVICE_INVALID;
    vk.phys = b->physicalDevice; vk.dev = b->device;
#define X(n) if (!(vk.n = (PFN_vk##n)vk.GetDeviceProcAddr(vk.dev, "vk" #n))) { ERR("no vk" #n); return XR_ERROR_GRAPHICS_DEVICE_INVALID; }
    VKD(X)
#undef X
    vk.GetPhysicalDeviceMemoryProperties(vk.phys, &vk.mem);
    vk.GetDeviceQueue(vk.dev, b->queueFamilyIndex, b->queueIndex, &vk.queue);
    VkCommandPoolCreateInfo pi{VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO, nullptr, 0, b->queueFamilyIndex};
    if (vk.CreateCommandPool(vk.dev, &pi, nullptr, &vk.pool)) return XR_ERROR_GRAPHICS_DEVICE_INVALID;
    LxrBuf q, r;
    q.put(ci->systemId);
    XrResult res = call(OP_CREATE_SESSION, q, r);
    LOG("session: %d", res);
    if (XR_FAILED(res)) { vk.DestroyCommandPool(vk.dev, vk.pool, nullptr); vk.pool = VK_NULL_HANDLE; return res; }
    *out = (XrSession)r.get<uint64_t>();
    return res;
}

struct Swapchain {
    Swapchain* next;
    uint64_t id;
    XrSwapchainCreateInfo ci;
    uint32_t n, layers, held[MAX_IMAGES], nheld;
    VkImage image[MAX_IMAGES];
    VkDeviceMemory imageMem[MAX_IMAGES], bufferMem[MAX_IMAGES];
    VkBuffer buffer[MAX_IMAGES];
    VkSemaphore sem[MAX_IMAGES];
    VkFence fence[MAX_IMAGES];
    bool busy[MAX_IMAGES];
    VkCommandBuffer cmd[MAX_IMAGES], first;  // first: sets the images' initial layout
};
static Swapchain* gChains;

static Swapchain* findChain(XrSwapchain h) {
    pthread_mutex_lock(&gVkLock);
    Swapchain* s = gChains;
    while (s && s->id != ID(h)) s = s->next;
    pthread_mutex_unlock(&gVkLock);
    return s;
}
static void freeChain(Swapchain* s) {  // gVkLock not held
    vk.DeviceWaitIdle(vk.dev);
    pthread_mutex_lock(&gVkLock);
    vk.FreeCommandBuffers(vk.dev, vk.pool, s->n, s->cmd);  // null entries are allowed
    vk.FreeCommandBuffers(vk.dev, vk.pool, 1, &s->first);
    pthread_mutex_unlock(&gVkLock);
    for (uint32_t i = 0; i < s->n; i++) {
        if (s->image[i]) vk.DestroyImage(vk.dev, s->image[i], nullptr);
        if (s->buffer[i]) vk.DestroyBuffer(vk.dev, s->buffer[i], nullptr);
        if (s->imageMem[i]) vk.FreeMemory(vk.dev, s->imageMem[i], nullptr);
        if (s->bufferMem[i]) vk.FreeMemory(vk.dev, s->bufferMem[i], nullptr);
        if (s->sem[i]) vk.DestroySemaphore(vk.dev, s->sem[i], nullptr);
        if (s->fence[i]) vk.DestroyFence(vk.dev, s->fence[i], nullptr);
    }
    free(s);
}
static XrResult XRAPI_CALL DestroySwapchain(XrSwapchain h) {
    pthread_mutex_lock(&gVkLock);
    Swapchain** p = &gChains;
    while (*p && (*p)->id != ID(h)) p = &(*p)->next;
    Swapchain* s = *p;
    if (s) *p = s->next;
    pthread_mutex_unlock(&gVkLock);
    if (!s) return XR_ERROR_HANDLE_INVALID;
    freeChain(s);
    return call1(OP_DESTROY_SWAPCHAIN, ID(h));
}
static XrResult XRAPI_CALL DestroySession(XrSession s) {
    while (gChains) DestroySwapchain((XrSwapchain)gChains->id);
    if (vk.pool) { vk.DestroyCommandPool(vk.dev, vk.pool, nullptr); vk.pool = VK_NULL_HANDLE; }
    return call1(OP_DESTROY_SESSION, ID(s));
}
static XrResult XRAPI_CALL BeginSession(XrSession s, const XrSessionBeginInfo* i) {
    LxrBuf q, r;
    q.put(ID(s)); q.put(i->primaryViewConfigurationType);
    return call(OP_BEGIN_SESSION, q, r);
}
static XrResult XRAPI_CALL EndSession(XrSession s) { return call1(OP_END_SESSION, ID(s)); }
static XrResult XRAPI_CALL RequestExitSession(XrSession s) { return call1(OP_REQUEST_EXIT, ID(s)); }

static uint32_t memoryType(uint32_t bits) {
    for (uint32_t i = 0; i < vk.mem.memoryTypeCount; i++)
        if (bits & 1u << i && vk.mem.memoryTypes[i].propertyFlags & VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT) return i;
    return bits ? __builtin_ctz(bits) : 0;
}
static VkImageMemoryBarrier barrier(VkImage img, VkImageLayout from, VkImageLayout to, VkAccessFlags src, VkAccessFlags dst) {
    return {VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER, nullptr, src, dst, from, to, VK_QUEUE_FAMILY_IGNORED, VK_QUEUE_FAMILY_IGNORED,
            img, {VK_IMAGE_ASPECT_COLOR_BIT, 0, VK_REMAINING_MIP_LEVELS, 0, VK_REMAINING_ARRAY_LAYERS}};
}

static bool makeImages(Swapchain* s, int* fds, uint64_t* bytes) {
    auto& ci = s->ci;
    uint32_t texel = lxrTexelSize(ci.format);
    *bytes = lxrMipOffset(ci.width, ci.height, s->layers, texel, ci.mipCount);
    VkImageUsageFlags usage = VK_IMAGE_USAGE_TRANSFER_SRC_BIT;
    if (ci.usageFlags & XR_SWAPCHAIN_USAGE_COLOR_ATTACHMENT_BIT) usage |= VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT;
    if (ci.usageFlags & XR_SWAPCHAIN_USAGE_UNORDERED_ACCESS_BIT) usage |= VK_IMAGE_USAGE_STORAGE_BIT;
    if (ci.usageFlags & XR_SWAPCHAIN_USAGE_TRANSFER_DST_BIT) usage |= VK_IMAGE_USAGE_TRANSFER_DST_BIT;
    if (ci.usageFlags & XR_SWAPCHAIN_USAGE_SAMPLED_BIT) usage |= VK_IMAGE_USAGE_SAMPLED_BIT;
    if (ci.usageFlags & XR_SWAPCHAIN_USAGE_INPUT_ATTACHMENT_BIT_KHR) usage |= VK_IMAGE_USAGE_INPUT_ATTACHMENT_BIT;
    // The layout transition below needs an image that can be an attachment.
    usage |= VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT;
    VkImageCreateFlags flags = 0;
    if (ci.usageFlags & XR_SWAPCHAIN_USAGE_MUTABLE_FORMAT_BIT) flags |= VK_IMAGE_CREATE_MUTABLE_FORMAT_BIT;
    if (ci.faceCount == 6) flags |= VK_IMAGE_CREATE_CUBE_COMPATIBLE_BIT;

    VkCommandBufferAllocateInfo ai{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO, nullptr, vk.pool, VK_COMMAND_BUFFER_LEVEL_PRIMARY, s->n};
    if (vk.AllocateCommandBuffers(vk.dev, &ai, s->cmd)) return false;
    ai.commandBufferCount = 1;
    if (vk.AllocateCommandBuffers(vk.dev, &ai, &s->first)) return false;
    VkCommandBuffer first = s->first;
    VkCommandBufferBeginInfo bi{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
    vk.BeginCommandBuffer(first, &bi);

    for (uint32_t i = 0; i < s->n; i++) {
        VkImageCreateInfo ii{VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO, nullptr, flags, VK_IMAGE_TYPE_2D, (VkFormat)ci.format,
                             {ci.width, ci.height, 1}, ci.mipCount, s->layers, VK_SAMPLE_COUNT_1_BIT, VK_IMAGE_TILING_OPTIMAL, usage,
                             VK_SHARING_MODE_EXCLUSIVE, 0, nullptr, VK_IMAGE_LAYOUT_UNDEFINED};
        VkMemoryRequirements mr;
        if (vk.CreateImage(vk.dev, &ii, nullptr, &s->image[i])) return false;
        vk.GetImageMemoryRequirements(vk.dev, s->image[i], &mr);
        VkMemoryAllocateInfo ma{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO, nullptr, mr.size, memoryType(mr.memoryTypeBits)};
        if (vk.AllocateMemory(vk.dev, &ma, nullptr, &s->imageMem[i]) || vk.BindImageMemory(vk.dev, s->image[i], s->imageMem[i], 0)) return false;

        VkExternalMemoryBufferCreateInfo eb{VK_STRUCTURE_TYPE_EXTERNAL_MEMORY_BUFFER_CREATE_INFO, nullptr, VK_EXTERNAL_MEMORY_HANDLE_TYPE_DMA_BUF_BIT_EXT};
        VkBufferCreateInfo bc{VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO, &eb, 0, *bytes, VK_BUFFER_USAGE_TRANSFER_DST_BIT, VK_SHARING_MODE_EXCLUSIVE, 0, nullptr};
        if (vk.CreateBuffer(vk.dev, &bc, nullptr, &s->buffer[i])) return false;
        vk.GetBufferMemoryRequirements(vk.dev, s->buffer[i], &mr);
        VkMemoryDedicatedAllocateInfo de{VK_STRUCTURE_TYPE_MEMORY_DEDICATED_ALLOCATE_INFO, nullptr, VK_NULL_HANDLE, s->buffer[i]};
        VkExportMemoryAllocateInfo ex{VK_STRUCTURE_TYPE_EXPORT_MEMORY_ALLOCATE_INFO, &de, VK_EXTERNAL_MEMORY_HANDLE_TYPE_DMA_BUF_BIT_EXT};
        ma = {VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO, &ex, mr.size, memoryType(mr.memoryTypeBits)};
        if (vk.AllocateMemory(vk.dev, &ma, nullptr, &s->bufferMem[i]) || vk.BindBufferMemory(vk.dev, s->buffer[i], s->bufferMem[i], 0)) return false;
        VkMemoryGetFdInfoKHR gf{VK_STRUCTURE_TYPE_MEMORY_GET_FD_INFO_KHR, nullptr, s->bufferMem[i], VK_EXTERNAL_MEMORY_HANDLE_TYPE_DMA_BUF_BIT_EXT};
        if (vk.GetMemoryFdKHR(vk.dev, &gf, &fds[i])) return false;

        VkExportSemaphoreCreateInfo es{VK_STRUCTURE_TYPE_EXPORT_SEMAPHORE_CREATE_INFO, nullptr, VK_EXTERNAL_SEMAPHORE_HANDLE_TYPE_SYNC_FD_BIT};
        VkSemaphoreCreateInfo si{VK_STRUCTURE_TYPE_SEMAPHORE_CREATE_INFO, &es, 0};
        VkFenceCreateInfo fi{VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
        if (vk.CreateSemaphore(vk.dev, &si, nullptr, &s->sem[i]) || vk.CreateFence(vk.dev, &fi, nullptr, &s->fence[i])) return false;

        auto to = barrier(s->image[i], VK_IMAGE_LAYOUT_UNDEFINED, VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL, 0, 0);
        vk.CmdPipelineBarrier(first, VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT, VK_PIPELINE_STAGE_ALL_COMMANDS_BIT, 0, 0, nullptr, 0, nullptr, 1, &to);

        // The copy a release submits; the same every time.
        VkCommandBuffer c = s->cmd[i];
        vk.BeginCommandBuffer(c, &bi);
        auto in = barrier(s->image[i], VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL,
                          VK_ACCESS_MEMORY_WRITE_BIT, VK_ACCESS_TRANSFER_READ_BIT);
        vk.CmdPipelineBarrier(c, VK_PIPELINE_STAGE_ALL_COMMANDS_BIT, VK_PIPELINE_STAGE_TRANSFER_BIT, 0, 0, nullptr, 0, nullptr, 1, &in);
        for (uint32_t m = 0; m < ci.mipCount; m++) {
            VkBufferImageCopy cp{lxrMipOffset(ci.width, ci.height, s->layers, texel, m), 0, 0, {VK_IMAGE_ASPECT_COLOR_BIT, m, 0, s->layers}, {0, 0, 0},
                                 {ci.width >> m ? ci.width >> m : 1, ci.height >> m ? ci.height >> m : 1, 1}};
            vk.CmdCopyImageToBuffer(c, s->image[i], VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL, s->buffer[i], 1, &cp);
        }
        auto back = barrier(s->image[i], VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL, VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL, 0, 0);
        VkMemoryBarrier mb{VK_STRUCTURE_TYPE_MEMORY_BARRIER, nullptr, VK_ACCESS_TRANSFER_WRITE_BIT, VK_ACCESS_MEMORY_READ_BIT};
        vk.CmdPipelineBarrier(c, VK_PIPELINE_STAGE_TRANSFER_BIT, VK_PIPELINE_STAGE_ALL_COMMANDS_BIT, 0, 1, &mb, 0, nullptr, 1, &back);
        if (vk.EndCommandBuffer(c)) return false;
    }
    vk.EndCommandBuffer(first);
    VkSubmitInfo su{VK_STRUCTURE_TYPE_SUBMIT_INFO, nullptr, 0, nullptr, nullptr, 1, &first, 0, nullptr};
    return !vk.QueueSubmit(vk.queue, 1, &su, VK_NULL_HANDLE);
}

static XrResult XRAPI_CALL EnumerateSwapchainFormats(XrSession h, uint32_t cap, uint32_t* count, int64_t* out) {
    LxrBuf q, r;
    q.put(ID(h));
    CHECK(call(OP_ENUM_FORMATS, q, r));
    return fill(r, cap, count, out);
}
static XrResult XRAPI_CALL CreateSwapchain(XrSession h, const XrSwapchainCreateInfo* ci, XrSwapchain* out) {
    LOG("swapchain %ux%u format %lld layers %u mips %u samples %u usage 0x%llx flags 0x%llx", ci->width, ci->height, (long long)ci->format,
        ci->arraySize, ci->mipCount, ci->sampleCount, (unsigned long long)ci->usageFlags, (unsigned long long)ci->createFlags);
    if (!lxrTexelSize(ci->format)) return XR_ERROR_SWAPCHAIN_FORMAT_UNSUPPORTED;
    if (ci->sampleCount != 1) return XR_ERROR_FEATURE_UNSUPPORTED;
    LxrBuf q, r;
    q.put(ID(h));
    XrSwapchainCreateInfo c = *ci;
    c.next = nullptr;
    q.put(c);
    CHECK(call(OP_CREATE_SWAPCHAIN, q, r));
    auto* s = (Swapchain*)calloc(1, sizeof(Swapchain));
    if (!s) return XR_ERROR_OUT_OF_MEMORY;
    s->id = r.get<uint64_t>(); s->n = r.get<uint32_t>(); s->ci = c; s->layers = c.arraySize * c.faceCount;
    if (r.bad || !s->n || s->n > MAX_IMAGES) {
        ERR("swapchain has %u images; 1 to %d are supported", s->n, MAX_IMAGES);
        call1(OP_DESTROY_SWAPCHAIN, s->id);
        free(s);
        return XR_ERROR_RUNTIME_FAILURE;
    }
    int fds[MAX_IMAGES];
    for (int& f : fds) f = -1;
    uint64_t bytes = 0;
    pthread_mutex_lock(&gVkLock);
    bool ok = makeImages(s, fds, &bytes);
    pthread_mutex_unlock(&gVkLock);
    XrResult res = XR_ERROR_RUNTIME_FAILURE;
    if (ok) {
        LxrBuf q2, r2;
        q2.put(s->id); q2.put(bytes);
        res = call(OP_ATTACH_BUFFERS, q2, r2, fds, s->n);
    }
    for (int f : fds) if (f >= 0) close(f);
    if (XR_FAILED(res)) {
        ERR("swapchain failed: images %d, helper %d", ok, res);
        call1(OP_DESTROY_SWAPCHAIN, s->id);
        freeChain(s);
        return res;
    }
    pthread_mutex_lock(&gVkLock);
    s->next = gChains; gChains = s;
    pthread_mutex_unlock(&gVkLock);
    *out = (XrSwapchain)s->id;
    return XR_SUCCESS;
}
static XrResult XRAPI_CALL EnumerateSwapchainImages(XrSwapchain h, uint32_t cap, uint32_t* count, XrSwapchainImageBaseHeader* out) {
    Swapchain* s = findChain(h);
    if (!s) return XR_ERROR_HANDLE_INVALID;
    *count = s->n;
    if (!cap) return XR_SUCCESS;
    if (cap < s->n) return XR_ERROR_SIZE_INSUFFICIENT;
    auto* v = (XrSwapchainImageVulkanKHR*)out;
    for (uint32_t i = 0; i < s->n; i++) v[i].image = s->image[i];
    return XR_SUCCESS;
}
static XrResult XRAPI_CALL AcquireSwapchainImage(XrSwapchain h, const XrSwapchainImageAcquireInfo*, uint32_t* index) {
    Swapchain* s = findChain(h);
    if (!s) return XR_ERROR_HANDLE_INVALID;
    if (s->nheld == s->n) return XR_ERROR_CALL_ORDER_INVALID;
    LxrBuf q, r;
    q.put(ID(h));
    CHECK(call(OP_ACQUIRE_IMAGE, q, r));
    *index = r.get<uint32_t>();
    if (*index >= s->n) return XR_ERROR_RUNTIME_FAILURE;
    s->held[s->nheld++] = *index;
    return XR_SUCCESS;
}
static XrResult XRAPI_CALL WaitSwapchainImage(XrSwapchain h, const XrSwapchainImageWaitInfo* i) {
    LxrBuf q, r;
    q.put(ID(h)); q.put(i->timeout);
    return call(OP_WAIT_IMAGE, q, r);
}
static XrResult XRAPI_CALL ReleaseSwapchainImage(XrSwapchain h, const XrSwapchainImageReleaseInfo*) {
    Swapchain* s = findChain(h);
    if (!s) return XR_ERROR_HANDLE_INVALID;
    if (!s->nheld) return XR_ERROR_CALL_ORDER_INVALID;
    uint32_t i = s->held[0];
    if (s->busy[i]) {
        vk.WaitForFences(vk.dev, 1, &s->fence[i], VK_TRUE, UINT64_MAX);
        vk.ResetFences(vk.dev, 1, &s->fence[i]);
        s->busy[i] = false;
    }
    VkSubmitInfo su{VK_STRUCTURE_TYPE_SUBMIT_INFO, nullptr, 0, nullptr, nullptr, 1, &s->cmd[i], 1, &s->sem[i]};
    if (vk.QueueSubmit(vk.queue, 1, &su, s->fence[i])) return XR_ERROR_RUNTIME_FAILURE;
    s->busy[i] = true;
    VkSemaphoreGetFdInfoKHR gi{VK_STRUCTURE_TYPE_SEMAPHORE_GET_FD_INFO_KHR, nullptr, s->sem[i], VK_EXTERNAL_SEMAPHORE_HANDLE_TYPE_SYNC_FD_BIT};
    int fd = -1;
    if (vk.GetSemaphoreFdKHR(vk.dev, &gi, &fd)) return XR_ERROR_RUNTIME_FAILURE;
    LxrBuf q, r;
    q.put(ID(h)); q.put(i);
    XrResult res = call(OP_RELEASE_IMAGE, q, r, &fd, fd >= 0 ? 1 : 0);  // -1: already finished
    if (fd >= 0) close(fd);
    memmove(s->held, s->held + 1, --s->nheld * sizeof *s->held);
    return res;
}

// ---------------------------------------------------------------- frames

static XrResult XRAPI_CALL WaitFrame(XrSession h, const XrFrameWaitInfo*, XrFrameState* f) {
    LxrBuf q, r;
    q.put(ID(h));
    CHECK(call(OP_WAIT_FRAME, q, r));
    f->predictedDisplayTime = r.get<XrTime>();
    f->predictedDisplayPeriod = r.get<XrDuration>();
    f->shouldRender = r.get<XrBool32>();
    return XR_SUCCESS;
}
static XrResult XRAPI_CALL BeginFrame(XrSession h, const XrFrameBeginInfo*) { return call1(OP_BEGIN_FRAME, ID(h)); }
static size_t layerSize(XrStructureType t) {
    switch (t) {
        case XR_TYPE_COMPOSITION_LAYER_QUAD: return sizeof(XrCompositionLayerQuad);
        case XR_TYPE_COMPOSITION_LAYER_CYLINDER_KHR: return sizeof(XrCompositionLayerCylinderKHR);
        default: return 0;
    }
}
static XrResult XRAPI_CALL EndFrame(XrSession h, const XrFrameEndInfo* e) {
    LxrBuf q, r;
    q.put(ID(h)); q.put(e->displayTime); q.put(e->environmentBlendMode);
    size_t at = q.n;
    uint32_t n = 0;
    q.put(n);
    for (uint32_t i = 0; i < e->layerCount; i++) {
        const XrCompositionLayerBaseHeader* l = e->layers[i];
        if (!l) return XR_ERROR_LAYER_INVALID;
        if (l->type == XR_TYPE_COMPOSITION_LAYER_PROJECTION) {
            auto* p = (const XrCompositionLayerProjection*)l;
            q.put(l->type); q.put(p->layerFlags); q.put(ID(p->space)); q.put(p->viewCount);
            q.bytes(p->views, p->viewCount * sizeof *p->views);
            n++;
        } else if (size_t size = layerSize(l->type)) {
            q.put(l->type); q.bytes(l, size);
            n++;
        } else {
            static bool told;
            if (!told) { told = true; ERR("ignoring composition layer type %d", l->type); }
        }
    }
    if (q.bad) return XR_ERROR_OUT_OF_MEMORY;
    memcpy(q.p + at, &n, sizeof n);
    return call(OP_END_FRAME, q, r);
}
static XrResult XRAPI_CALL LocateViews(XrSession h, const XrViewLocateInfo* i, XrViewState* st, uint32_t cap, uint32_t* count, XrView* v) {
    LxrBuf q, r;
    q.put(ID(h)); q.put(i->viewConfigurationType); q.put(i->displayTime); q.put(ID(i->space));
    CHECK(call(OP_LOCATE_VIEWS, q, r));
    st->viewStateFlags = r.get<XrViewStateFlags>();
    uint32_t n = r.count(sizeof(XrPosef) + sizeof(XrFovf));
    *count = n;
    if (!cap) return XR_SUCCESS;
    if (cap < n) return XR_ERROR_SIZE_INSUFFICIENT;
    for (uint32_t k = 0; k < n; k++) { v[k].pose = r.get<XrPosef>(); v[k].fov = r.get<XrFovf>(); }
    return XR_SUCCESS;
}

// ---------------------------------------------------------------- views and spaces

static XrResult XRAPI_CALL EnumerateViewConfigurations(XrInstance, XrSystemId id, uint32_t cap, uint32_t* n, XrViewConfigurationType* out) {
    LxrBuf q, r;
    q.put(id);
    CHECK(call(OP_ENUM_VIEW_CONFIGS, q, r));
    return fill(r, cap, n, out);
}
static XrResult XRAPI_CALL GetViewConfigurationProperties(XrInstance, XrSystemId id, XrViewConfigurationType t, XrViewConfigurationProperties* p) {
    LxrBuf q, r;
    q.put(id); q.put(t);
    CHECK(call(OP_VIEW_CONFIG_PROPERTIES, q, r));
    p->viewConfigurationType = t;
    p->fovMutable = r.get<XrBool32>();
    return XR_SUCCESS;
}
static XrResult XRAPI_CALL EnumerateViewConfigurationViews(XrInstance, XrSystemId id, XrViewConfigurationType t, uint32_t cap, uint32_t* count,
                                                           XrViewConfigurationView* out) {
    LxrBuf q, r;
    q.put(id); q.put(t);
    CHECK(call(OP_ENUM_VIEW_CONFIG_VIEWS, q, r));
    uint32_t n = r.count(sizeof(XrViewConfigurationView));
    *count = n;
    if (!cap) return XR_SUCCESS;
    if (cap < n) return XR_ERROR_SIZE_INSUFFICIENT;
    for (uint32_t i = 0; i < n; i++) {
        auto v = r.get<XrViewConfigurationView>();
        v.next = out[i].next;
        out[i] = v;
        LOG("view %u: %ux%u recommended", i, v.recommendedImageRectWidth, v.recommendedImageRectHeight);
    }
    return XR_SUCCESS;
}
static XrResult XRAPI_CALL EnumerateReferenceSpaces(XrSession h, uint32_t cap, uint32_t* n, XrReferenceSpaceType* out) {
    LxrBuf q, r;
    q.put(ID(h));
    CHECK(call(OP_ENUM_REFERENCE_SPACES, q, r));
    return fill(r, cap, n, out);
}
static XrResult XRAPI_CALL CreateReferenceSpace(XrSession h, const XrReferenceSpaceCreateInfo* i, XrSpace* out) {
    LxrBuf q, r;
    q.put(ID(h)); q.put(i->referenceSpaceType); q.put(i->poseInReferenceSpace);
    CHECK(call(OP_CREATE_REFERENCE_SPACE, q, r));
    *out = (XrSpace)r.get<uint64_t>();
    return XR_SUCCESS;
}
static XrResult XRAPI_CALL GetReferenceSpaceBoundsRect(XrSession h, XrReferenceSpaceType t, XrExtent2Df* b) {
    LxrBuf q, r;
    q.put(ID(h)); q.put(t);
    XrResult res = call(OP_SPACE_BOUNDS, q, r);
    *b = r.get<XrExtent2Df>();
    return res;
}
static XrResult XRAPI_CALL CreateActionSpace(XrSession h, const XrActionSpaceCreateInfo* i, XrSpace* out) {
    LxrBuf q, r;
    q.put(ID(h)); q.put(ID(i->action)); q.put(i->subactionPath); q.put(i->poseInActionSpace);
    CHECK(call(OP_CREATE_ACTION_SPACE, q, r));
    *out = (XrSpace)r.get<uint64_t>();
    return XR_SUCCESS;
}
static XrResult XRAPI_CALL DestroySpace(XrSpace s) { return call1(OP_DESTROY_SPACE, ID(s)); }

static XrResult locate(XrSpace base, XrTime t, uint32_t n, const XrSpace* spaces, LxrBuf& r) {
    LxrBuf q;
    q.put(ID(base)); q.put(t); q.put(n);
    for (uint32_t i = 0; i < n; i++) q.put(ID(spaces[i]));
    return call(OP_LOCATE_SPACES, q, r);
}
static XrResult XRAPI_CALL LocateSpace(XrSpace s, XrSpace base, XrTime t, XrSpaceLocation* l) {
    LxrBuf r;
    CHECK(locate(base, t, 1, &s, r));
    l->locationFlags = r.get<XrSpaceLocationFlags>();
    l->pose = r.get<XrPosef>();
    auto vf = r.get<XrSpaceVelocityFlags>();
    auto lin = r.get<XrVector3f>(), ang = r.get<XrVector3f>();
    if (auto* v = (XrSpaceVelocity*)findNext(l->next, XR_TYPE_SPACE_VELOCITY)) {
        v->velocityFlags = vf; v->linearVelocity = lin; v->angularVelocity = ang;
    }
    return XR_SUCCESS;
}
static XrResult XRAPI_CALL LocateSpaces(XrSession, const XrSpacesLocateInfo* i, XrSpaceLocations* out) {
    LxrBuf r;
    if (out->locationCount != i->spaceCount) return XR_ERROR_VALIDATION_FAILURE;
    CHECK(locate(i->baseSpace, i->time, i->spaceCount, i->spaces, r));
    auto* v = (XrSpaceVelocities*)findNext(out->next, XR_TYPE_SPACE_VELOCITIES);
    for (uint32_t k = 0; k < i->spaceCount; k++) {
        out->locations[k].locationFlags = r.get<XrSpaceLocationFlags>();
        out->locations[k].pose = r.get<XrPosef>();
        XrSpaceVelocityData d;
        d.velocityFlags = r.get<XrSpaceVelocityFlags>();
        d.linearVelocity = r.get<XrVector3f>(); d.angularVelocity = r.get<XrVector3f>();
        if (v && k < v->velocityCount) v->velocities[k] = d;
    }
    return XR_SUCCESS;
}

// ---------------------------------------------------------------- input

static XrResult XRAPI_CALL StringToPath(XrInstance, const char* s, XrPath* p) {
    LxrBuf q, r;
    q.str(s);
    CHECK(call(OP_STRING_TO_PATH, q, r));
    *p = r.get<XrPath>();
    return XR_SUCCESS;
}
static XrResult XRAPI_CALL PathToString(XrInstance, XrPath p, uint32_t cap, uint32_t* n, char* out) {
    LxrBuf q, r;
    q.put(p);
    CHECK(call(OP_PATH_TO_STRING, q, r));
    return fillText(r, cap, n, out);
}
static XrResult XRAPI_CALL CreateActionSet(XrInstance, const XrActionSetCreateInfo* i, XrActionSet* out) {
    LxrBuf q, r;
    q.str(i->actionSetName); q.str(i->localizedActionSetName); q.put(i->priority);
    CHECK(call(OP_CREATE_ACTION_SET, q, r));
    *out = (XrActionSet)r.get<uint64_t>();
    return XR_SUCCESS;
}
static XrResult XRAPI_CALL DestroyActionSet(XrActionSet s) { return call1(OP_DESTROY_ACTION_SET, ID(s)); }
static XrResult XRAPI_CALL CreateAction(XrActionSet s, const XrActionCreateInfo* i, XrAction* out) {
    LxrBuf q, r;
    q.put(ID(s)); q.str(i->actionName); q.str(i->localizedActionName); q.put(i->actionType); q.put(i->countSubactionPaths);
    q.bytes(i->subactionPaths, i->countSubactionPaths * sizeof(XrPath));
    CHECK(call(OP_CREATE_ACTION, q, r));
    *out = (XrAction)r.get<uint64_t>();
    return XR_SUCCESS;
}
static XrResult XRAPI_CALL DestroyAction(XrAction a) { return call1(OP_DESTROY_ACTION, ID(a)); }
static XrResult XRAPI_CALL SuggestInteractionProfileBindings(XrInstance, const XrInteractionProfileSuggestedBinding* s) {
    LxrBuf q, r;
    q.put(s->interactionProfile); q.put(s->countSuggestedBindings);
    for (uint32_t i = 0; i < s->countSuggestedBindings; i++) { q.put(ID(s->suggestedBindings[i].action)); q.put(s->suggestedBindings[i].binding); }
    XrResult res = call(OP_SUGGEST_BINDINGS, q, r);
    char name[XR_MAX_PATH_LENGTH];
    if (r.text(name, sizeof name)) LOG("bindings for %s: %u, result %d", name, s->countSuggestedBindings, res);
    return res;
}
static XrResult XRAPI_CALL AttachSessionActionSets(XrSession h, const XrSessionActionSetsAttachInfo* i) {
    LxrBuf q, r;
    q.put(ID(h)); q.put(i->countActionSets);
    for (uint32_t k = 0; k < i->countActionSets; k++) q.put(ID(i->actionSets[k]));
    return call(OP_ATTACH_ACTION_SETS, q, r);
}
static XrResult XRAPI_CALL GetCurrentInteractionProfile(XrSession h, XrPath top, XrInteractionProfileState* s) {
    LxrBuf q, r;
    q.put(ID(h)); q.put(top);
    CHECK(call(OP_CURRENT_PROFILE, q, r));
    s->interactionProfile = r.get<XrPath>();
    return XR_SUCCESS;
}
template <class S> static XrResult actionState(XrSession h, const XrActionStateGetInfo* i, S* out) {
    LxrBuf q, r;
    q.put(ID(h)); q.put(ID(i->action)); q.put(i->subactionPath); q.put(out->type);
    CHECK(call(OP_ACTION_STATE, q, r));
    void* next = out->next;
    *out = r.get<S>();
    out->next = next;
    return r.bad ? XR_ERROR_RUNTIME_FAILURE : XR_SUCCESS;
}
static XrResult XRAPI_CALL GetActionStateBoolean(XrSession h, const XrActionStateGetInfo* i, XrActionStateBoolean* s) { return actionState(h, i, s); }
static XrResult XRAPI_CALL GetActionStateFloat(XrSession h, const XrActionStateGetInfo* i, XrActionStateFloat* s) { return actionState(h, i, s); }
static XrResult XRAPI_CALL GetActionStateVector2f(XrSession h, const XrActionStateGetInfo* i, XrActionStateVector2f* s) { return actionState(h, i, s); }
static XrResult XRAPI_CALL GetActionStatePose(XrSession h, const XrActionStateGetInfo* i, XrActionStatePose* s) { return actionState(h, i, s); }
static XrResult XRAPI_CALL SyncActions(XrSession h, const XrActionsSyncInfo* i) {
    LxrBuf q, r;
    q.put(ID(h)); q.put(i->countActiveActionSets);
    for (uint32_t k = 0; k < i->countActiveActionSets; k++) { q.put(ID(i->activeActionSets[k].actionSet)); q.put(i->activeActionSets[k].subactionPath); }
    return call(OP_SYNC_ACTIONS, q, r);
}
static XrResult XRAPI_CALL EnumerateBoundSourcesForAction(XrSession h, const XrBoundSourcesForActionEnumerateInfo* i, uint32_t cap, uint32_t* n, XrPath* out) {
    LxrBuf q, r;
    q.put(ID(h)); q.put(ID(i->action));
    CHECK(call(OP_BOUND_SOURCES, q, r));
    return fill(r, cap, n, out);
}
static XrResult XRAPI_CALL GetInputSourceLocalizedName(XrSession h, const XrInputSourceLocalizedNameGetInfo* i, uint32_t cap, uint32_t* n, char* out) {
    LxrBuf q, r;
    q.put(ID(h)); q.put(i->sourcePath); q.put(i->whichComponents);
    CHECK(call(OP_SOURCE_NAME, q, r));
    return fillText(r, cap, n, out);
}
static XrResult XRAPI_CALL ApplyHapticFeedback(XrSession h, const XrHapticActionInfo* i, const XrHapticBaseHeader* f) {
    if (f->type != XR_TYPE_HAPTIC_VIBRATION) return XR_SUCCESS;
    auto* v = (const XrHapticVibration*)f;
    LxrBuf q, r;
    q.put(ID(h)); q.put(ID(i->action)); q.put(i->subactionPath); q.put(v->duration); q.put(v->frequency); q.put(v->amplitude);
    return call(OP_APPLY_HAPTIC, q, r);
}
static XrResult XRAPI_CALL StopHapticFeedback(XrSession h, const XrHapticActionInfo* i) {
    LxrBuf q, r;
    q.put(ID(h)); q.put(ID(i->action)); q.put(i->subactionPath);
    return call(OP_STOP_HAPTIC, q, r);
}

// ---------------------------------------------------------------- extensions

static XrResult XRAPI_CALL GetVisibilityMaskKHR(XrSession h, XrViewConfigurationType t, uint32_t view, XrVisibilityMaskTypeKHR m, XrVisibilityMaskKHR* out) {
    LxrBuf q, r;
    q.put(ID(h)); q.put(t); q.put(view); q.put(m);
    CHECK(call(OP_VISIBILITY_MASK, q, r));
    uint32_t nv = r.count(sizeof(XrVector2f));
    const uint8_t* v = r.take(nv * sizeof(XrVector2f));
    uint32_t ni = r.count(sizeof(uint32_t));
    const uint8_t* x = r.take(ni * sizeof(uint32_t));
    if (r.bad) return XR_ERROR_RUNTIME_FAILURE;
    out->vertexCountOutput = nv; out->indexCountOutput = ni;
    if (!out->vertexCapacityInput && !out->indexCapacityInput) return XR_SUCCESS;
    if (out->vertexCapacityInput < nv || out->indexCapacityInput < ni) return XR_ERROR_SIZE_INSUFFICIENT;
    if (nv) memcpy(out->vertices, v, nv * sizeof(XrVector2f));
    if (ni) memcpy(out->indices, x, ni * sizeof(uint32_t));
    return XR_SUCCESS;
}
static XrResult XRAPI_CALL ConvertTimespecTimeToTimeKHR(XrInstance, const timespec* t, XrTime* out) {
    LxrBuf q, r;
    q.put<uint32_t>(0); q.put<int64_t>(t->tv_sec * 1000000000ll + t->tv_nsec);
    CHECK(call(OP_CONVERT_TIME, q, r));
    *out = r.get<int64_t>();
    return XR_SUCCESS;
}
static XrResult XRAPI_CALL ConvertTimeToTimespecTimeKHR(XrInstance, XrTime t, timespec* out) {
    LxrBuf q, r;
    q.put<uint32_t>(1); q.put<int64_t>(t);
    CHECK(call(OP_CONVERT_TIME, q, r));
    int64_t ns = r.get<int64_t>();
    out->tv_sec = ns / 1000000000; out->tv_nsec = ns % 1000000000;
    return XR_SUCCESS;
}
static XrResult XRAPI_CALL EnumerateDisplayRefreshRatesFB(XrSession h, uint32_t cap, uint32_t* n, float* out) {
    LxrBuf q, r;
    q.put(ID(h));
    CHECK(call(OP_ENUM_REFRESH_RATES, q, r));
    return fill(r, cap, n, out);
}
static XrResult XRAPI_CALL GetDisplayRefreshRateFB(XrSession h, float* out) {
    LxrBuf q, r;
    q.put(ID(h));
    CHECK(call(OP_GET_REFRESH_RATE, q, r));
    *out = r.get<float>();
    return XR_SUCCESS;
}
static XrResult XRAPI_CALL RequestDisplayRefreshRateFB(XrSession h, float rate) {
    LxrBuf q, r;
    q.put(ID(h)); q.put(rate);
    return call(OP_REQUEST_REFRESH_RATE, q, r);
}
static XrResult XRAPI_CALL CreateHandTrackerEXT(XrSession h, const XrHandTrackerCreateInfoEXT* i, XrHandTrackerEXT* out) {
    LxrBuf q, r;
    q.put(ID(h)); q.put(i->hand); q.put(i->handJointSet);
    CHECK(call(OP_CREATE_HAND_TRACKER, q, r));
    *out = (XrHandTrackerEXT)r.get<uint64_t>();
    return XR_SUCCESS;
}
static XrResult XRAPI_CALL DestroyHandTrackerEXT(XrHandTrackerEXT t) { return call1(OP_DESTROY_HAND_TRACKER, ID(t)); }
static XrResult XRAPI_CALL LocateHandJointsEXT(XrHandTrackerEXT t, const XrHandJointsLocateInfoEXT* i, XrHandJointLocationsEXT* out) {
    LxrBuf q, r;
    q.put(ID(t)); q.put(ID(i->baseSpace)); q.put(i->time);
    CHECK(call(OP_LOCATE_HAND, q, r));
    out->isActive = r.get<XrBool32>();
    auto* v = (XrHandJointVelocitiesEXT*)findNext(out->next, XR_TYPE_HAND_JOINT_VELOCITIES_EXT);
    for (uint32_t k = 0; k < XR_HAND_JOINT_COUNT_EXT; k++) {
        auto l = r.get<XrHandJointLocationEXT>();
        auto s = r.get<XrHandJointVelocityEXT>();
        if (k < out->jointCount) out->jointLocations[k] = l;
        if (v && k < v->jointCount) v->jointVelocities[k] = s;
    }
    return XR_SUCCESS;
}
static XrResult XRAPI_CALL SetAndroidApplicationThreadKHR(XrSession, int32_t, uint32_t) { return XR_SUCCESS; }
static XrResult XRAPI_CALL PerfSettingsSetPerformanceLevelEXT(XrSession, XrPerfSettingsDomainEXT, XrPerfSettingsLevelEXT) { return XR_SUCCESS; }

// ---------------------------------------------------------------- entry points

static XrResult XRAPI_CALL GetInstanceProcAddr(XrInstance inst, const char* name, PFN_xrVoidFunction* out);
#define F(n) {"xr" #n, (PFN_xrVoidFunction)n}
static const struct { const char* name; PFN_xrVoidFunction f; } kFunctions[] = {
    F(GetInstanceProcAddr), F(EnumerateInstanceExtensionProperties), F(EnumerateApiLayerProperties), F(InitializeLoaderKHR), F(CreateInstance),
    F(DestroyInstance), F(GetInstanceProperties), F(PollEvent), F(ResultToString), F(StructureTypeToString), F(GetSystem), F(GetSystemProperties),
    F(EnumerateEnvironmentBlendModes), F(GetVulkanInstanceExtensionsKHR), F(GetVulkanDeviceExtensionsKHR), F(GetVulkanGraphicsDeviceKHR),
    {"xrGetVulkanGraphicsRequirementsKHR", (PFN_xrVoidFunction)GetVulkanGraphicsRequirements},
    {"xrGetVulkanGraphicsRequirements2KHR", (PFN_xrVoidFunction)GetVulkanGraphicsRequirements},
    F(CreateVulkanInstanceKHR), F(GetVulkanGraphicsDevice2KHR), F(CreateVulkanDeviceKHR), F(CreateSession), F(DestroySession), F(BeginSession),
    F(EndSession), F(RequestExitSession), F(EnumerateSwapchainFormats), F(CreateSwapchain), F(DestroySwapchain), F(EnumerateSwapchainImages),
    F(AcquireSwapchainImage), F(WaitSwapchainImage), F(ReleaseSwapchainImage), F(WaitFrame), F(BeginFrame), F(EndFrame), F(LocateViews),
    F(EnumerateViewConfigurations), F(GetViewConfigurationProperties), F(EnumerateViewConfigurationViews), F(EnumerateReferenceSpaces),
    F(CreateReferenceSpace), F(GetReferenceSpaceBoundsRect), F(CreateActionSpace), F(DestroySpace), F(LocateSpace), F(LocateSpaces),
    {"xrLocateSpacesKHR", (PFN_xrVoidFunction)LocateSpaces},
    F(StringToPath), F(PathToString), F(CreateActionSet), F(DestroyActionSet), F(CreateAction), F(DestroyAction), F(SuggestInteractionProfileBindings),
    F(AttachSessionActionSets), F(GetCurrentInteractionProfile), F(GetActionStateBoolean), F(GetActionStateFloat), F(GetActionStateVector2f),
    F(GetActionStatePose), F(SyncActions), F(EnumerateBoundSourcesForAction), F(GetInputSourceLocalizedName), F(ApplyHapticFeedback),
    F(StopHapticFeedback), F(GetVisibilityMaskKHR), F(ConvertTimespecTimeToTimeKHR), F(ConvertTimeToTimespecTimeKHR),
    F(EnumerateDisplayRefreshRatesFB), F(GetDisplayRefreshRateFB), F(RequestDisplayRefreshRateFB), F(CreateHandTrackerEXT), F(DestroyHandTrackerEXT),
    F(LocateHandJointsEXT), F(SetAndroidApplicationThreadKHR), F(PerfSettingsSetPerformanceLevelEXT),
};
static XrResult XRAPI_CALL GetInstanceProcAddr(XrInstance, const char* name, PFN_xrVoidFunction* out) {
    for (auto& f : kFunctions) if (!strcmp(f.name, name)) { *out = f.f; return XR_SUCCESS; }
    *out = nullptr;
    return XR_ERROR_FUNCTION_UNSUPPORTED;
}

extern "C" __attribute__((visibility("default"))) XrResult XRAPI_CALL
xrNegotiateLoaderRuntimeInterface(const XrNegotiateLoaderInfo* info, XrNegotiateRuntimeRequest* req) {
    if (!info || !req || info->structType != XR_LOADER_INTERFACE_STRUCT_LOADER_INFO || req->structType != XR_LOADER_INTERFACE_STRUCT_RUNTIME_REQUEST ||
        info->minInterfaceVersion > XR_CURRENT_LOADER_RUNTIME_VERSION || info->maxInterfaceVersion < XR_CURRENT_LOADER_RUNTIME_VERSION)
        return XR_ERROR_INITIALIZATION_FAILED;
    req->runtimeInterfaceVersion = XR_CURRENT_LOADER_RUNTIME_VERSION;
    req->runtimeApiVersion = XR_CURRENT_API_VERSION;
    req->getInstanceProcAddr = GetInstanceProcAddr;
    return XR_SUCCESS;
}
