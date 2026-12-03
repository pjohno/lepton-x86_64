// SPDX-License-Identifier: MIT
#include <android/native_window_jni.h>
#include <jni.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define VK_USE_PLATFORM_ANDROID_KHR
#include <vulkan/vulkan.h>

#define CHECK(condition, message) \
  do {                            \
    if (!(condition)) {           \
      failure = message;          \
      goto cleanup;               \
    }                             \
  } while (0)
#define CALL(command)                      \
  do {                                     \
    result = (command);                    \
    CHECK(result == VK_SUCCESS, #command); \
  } while (0)

JNIEXPORT jstring JNICALL
Java_dev_lepton_leptronator_vulkan_MainActivity_render(JNIEnv* env,
                                                       jclass ignored,
                                                       jobject java_surface) {
  ANativeWindow* window = ANativeWindow_fromSurface(env, java_surface);
  VkInstance instance = VK_NULL_HANDLE;
  VkSurfaceKHR surface = VK_NULL_HANDLE;
  VkDevice device = VK_NULL_HANDLE;
  VkSwapchainKHR swapchain = VK_NULL_HANDLE;
  VkCommandPool pool = VK_NULL_HANDLE;
  VkCommandBuffer cmd = VK_NULL_HANDLE;
  VkBuffer buffer = VK_NULL_HANDLE;
  VkDeviceMemory memory = VK_NULL_HANDLE;
  VkSemaphore image_available = VK_NULL_HANDLE;
  VkFence finished = VK_NULL_HANDLE;
  VkQueueFamilyProperties* families = NULL;
  VkSurfaceFormatKHR* formats = NULL;
  VkImage* images = NULL;
  void* mapped = NULL;
  VkResult result = VK_SUCCESS;
  const char* failure = NULL;
  VkPhysicalDeviceProperties2 properties = {
      .sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PROPERTIES_2,
  };
  VkPhysicalDeviceSubgroupProperties subgroup = {
      .sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_SUBGROUP_PROPERTIES,
  };
  VkPhysicalDeviceIDProperties id = {
      .sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_ID_PROPERTIES,
      .pNext = &subgroup,
  };
  char report[512];
  CHECK(window, "ANativeWindow_fromSurface");

  PFN_vkEnumerateInstanceVersion instance_version =
      (PFN_vkEnumerateInstanceVersion)vkGetInstanceProcAddr(
          NULL, "vkEnumerateInstanceVersion");
  CHECK(instance_version, "global ProcAddr");
  CHECK(!vkGetInstanceProcAddr(NULL, "vkCreateAndroidSurfaceKHR"),
        "invalid global command");
  CHECK(!vkGetInstanceProcAddr(NULL, "vkMapMemory2"),
        "Vulkan 1.4 command advertised");
  uint32_t version;
  CALL(instance_version(&version));
  CHECK(version >= VK_API_VERSION_1_1 &&
            version < VK_MAKE_API_VERSION(0, 1, 4, 0),
        "instance API version");
  const char* instance_extensions[] = {VK_KHR_SURFACE_EXTENSION_NAME,
                                       VK_KHR_ANDROID_SURFACE_EXTENSION_NAME};
  VkApplicationInfo app = {
      .sType = VK_STRUCTURE_TYPE_APPLICATION_INFO,
      .pApplicationName = "Lepton Vulkan checks",
      .apiVersion = VK_API_VERSION_1_1,
  };
  VkInstanceCreateInfo instance_info = {
      .sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO,
      .pApplicationInfo = &app,
      .enabledExtensionCount = 2,
      .ppEnabledExtensionNames = instance_extensions,
  };
  CALL(vkCreateInstance(&instance_info, NULL, &instance));

  PFN_vkCreateAndroidSurfaceKHR create_surface =
      (PFN_vkCreateAndroidSurfaceKHR)vkGetInstanceProcAddr(
          instance, "vkCreateAndroidSurfaceKHR");
  CHECK(create_surface, "Android surface ProcAddr");
  VkAndroidSurfaceCreateInfoKHR surface_info = {
      .sType = VK_STRUCTURE_TYPE_ANDROID_SURFACE_CREATE_INFO_KHR,
      .window = window,
  };
  CALL(create_surface(instance, &surface_info, NULL, &surface));

  uint32_t count = 1;
  VkPhysicalDevice physical = VK_NULL_HANDLE;
  result = vkEnumeratePhysicalDevices(instance, &count, &physical);
  CHECK((result == VK_SUCCESS || result == VK_INCOMPLETE) && count == 1,
        "physical device");
  properties.pNext = &id;
  PFN_vkGetPhysicalDeviceProperties2 get_properties =
      (PFN_vkGetPhysicalDeviceProperties2)vkGetInstanceProcAddr(
          instance, "vkGetPhysicalDeviceProperties2");
  CHECK(get_properties, "physical device ProcAddr");
  get_properties(physical, &properties);
  const uint8_t zero_uuid[VK_UUID_SIZE] = {0};
  CHECK(
      properties.properties.apiVersion >= VK_API_VERSION_1_1 &&
          properties.properties.apiVersion < VK_MAKE_API_VERSION(0, 1, 4, 0) &&
          subgroup.subgroupSize &&
          memcmp(id.deviceUUID, zero_uuid, VK_UUID_SIZE) != 0 &&
          id.pNext == &subgroup && properties.pNext == &id,
      "device API version or pNext property chain");
  VkPhysicalDeviceProperties direct_properties;
  vkGetPhysicalDeviceProperties(physical, &direct_properties);
  CHECK(direct_properties.apiVersion == properties.properties.apiVersion,
        "direct and queried device versions");

  count = 0;
  vkGetPhysicalDeviceQueueFamilyProperties(physical, &count, NULL);
  families = calloc(count, sizeof(*families));
  CHECK(families && count, "queue family allocation");
  vkGetPhysicalDeviceQueueFamilyProperties(physical, &count, families);
  uint32_t family;
  for (family = 0; family < count; ++family) {
    VkBool32 present = VK_FALSE;
    CALL(vkGetPhysicalDeviceSurfaceSupportKHR(physical, family, surface,
                                              &present));
    if (present && (families[family].queueFlags & VK_QUEUE_GRAPHICS_BIT)) break;
  }
  CHECK(family < count, "graphics and present queue");
  float priority = 1;
  VkDeviceQueueCreateInfo queue_info = {
      .sType = VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO,
      .queueFamilyIndex = family,
      .queueCount = 1,
      .pQueuePriorities = &priority,
  };
  const char* device_extension = VK_KHR_SWAPCHAIN_EXTENSION_NAME;
  VkDeviceCreateInfo device_info = {
      .sType = VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO,
      .queueCreateInfoCount = 1,
      .pQueueCreateInfos = &queue_info,
      .enabledExtensionCount = 1,
      .ppEnabledExtensionNames = &device_extension,
  };
  CALL(vkCreateDevice(physical, &device_info, NULL, &device));
  VkQueue queue;
  vkGetDeviceQueue(device, family, 0, &queue);
  PFN_vkQueuePresentKHR present_image =
      (PFN_vkQueuePresentKHR)vkGetDeviceProcAddr(device, "vkQueuePresentKHR");
  CHECK(present_image &&
            !vkGetDeviceProcAddr(device, "vkCmdPushDescriptorSetKHR") &&
            !vkGetDeviceProcAddr(device, "vkMapMemory2"),
        "device ProcAddr visibility");

  VkSurfaceCapabilitiesKHR caps;
  CALL(vkGetPhysicalDeviceSurfaceCapabilitiesKHR(physical, surface, &caps));
  const VkImageUsageFlags usage =
      VK_IMAGE_USAGE_TRANSFER_DST_BIT | VK_IMAGE_USAGE_TRANSFER_SRC_BIT;
  CHECK((caps.supportedUsageFlags & usage) == usage,
        "swapchain transfer usage");
  CALL(vkGetPhysicalDeviceSurfaceFormatsKHR(physical, surface, &count, NULL));
  formats = calloc(count, sizeof(*formats));
  CHECK(formats && count, "surface format allocation");
  CALL(
      vkGetPhysicalDeviceSurfaceFormatsKHR(physical, surface, &count, formats));
  VkSurfaceFormatKHR format = {.format = VK_FORMAT_UNDEFINED};
  for (uint32_t i = 0; i < count; ++i) {
    if (formats[i].format == VK_FORMAT_R8G8B8A8_UNORM ||
        formats[i].format == VK_FORMAT_B8G8R8A8_UNORM) {
      format = formats[i];
      break;
    }
  }
  CHECK(format.format != VK_FORMAT_UNDEFINED, "8-bit swapchain format");
  VkExtent2D extent = caps.currentExtent;
  if (extent.width == UINT32_MAX) {
    extent = (VkExtent2D){ANativeWindow_getWidth(window),
                          ANativeWindow_getHeight(window)};
  }
  CHECK(extent.width && extent.height, "surface extent");
  VkSwapchainCreateInfoKHR swap_info = {
      .sType = VK_STRUCTURE_TYPE_SWAPCHAIN_CREATE_INFO_KHR,
      .surface = surface,
      .minImageCount = caps.minImageCount,
      .imageFormat = format.format,
      .imageColorSpace = format.colorSpace,
      .imageExtent = extent,
      .imageArrayLayers = 1,
      .imageUsage = usage,
      .imageSharingMode = VK_SHARING_MODE_EXCLUSIVE,
      .preTransform = caps.currentTransform,
      .compositeAlpha =
          caps.supportedCompositeAlpha & (~caps.supportedCompositeAlpha + 1),
      .presentMode = VK_PRESENT_MODE_FIFO_KHR,
      .clipped = VK_TRUE,
  };
  CALL(vkCreateSwapchainKHR(device, &swap_info, NULL, &swapchain));
  CALL(vkGetSwapchainImagesKHR(device, swapchain, &count, NULL));
  images = calloc(count, sizeof(*images));
  CHECK(images && count, "swapchain image allocation");
  CALL(vkGetSwapchainImagesKHR(device, swapchain, &count, images));

  VkBufferCreateInfo buffer_info = {
      .sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO,
      .size = (VkDeviceSize)extent.width * extent.height * 4,
      .usage = VK_BUFFER_USAGE_TRANSFER_DST_BIT,
      .sharingMode = VK_SHARING_MODE_EXCLUSIVE,
  };
  CALL(vkCreateBuffer(device, &buffer_info, NULL, &buffer));
  VkMemoryRequirements requirements;
  vkGetBufferMemoryRequirements(device, buffer, &requirements);
  VkPhysicalDeviceMemoryProperties memprops;
  vkGetPhysicalDeviceMemoryProperties(physical, &memprops);
  const VkMemoryPropertyFlags needed = VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT |
                                       VK_MEMORY_PROPERTY_HOST_COHERENT_BIT;
  uint32_t type;
  for (type = 0; type < memprops.memoryTypeCount; ++type) {
    if ((requirements.memoryTypeBits & (1u << type)) &&
        (memprops.memoryTypes[type].propertyFlags & needed) == needed)
      break;
  }
  CHECK(type < memprops.memoryTypeCount, "coherent readback memory type");
  VkMemoryAllocateInfo allocation = {
      .sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO,
      .allocationSize = requirements.size,
      .memoryTypeIndex = type,
  };
  CALL(vkAllocateMemory(device, &allocation, NULL, &memory));
  CALL(vkBindBufferMemory(device, buffer, memory, 0));

  VkCommandPoolCreateInfo pool_info = {
      .sType = VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO,
      .queueFamilyIndex = family,
  };
  CALL(vkCreateCommandPool(device, &pool_info, NULL, &pool));
  VkCommandBufferAllocateInfo command_info = {
      .sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO,
      .commandPool = pool,
      .level = VK_COMMAND_BUFFER_LEVEL_PRIMARY,
      .commandBufferCount = 1,
  };
  CALL(vkAllocateCommandBuffers(device, &command_info, &cmd));
  VkSemaphoreCreateInfo sem_info = {
      .sType = VK_STRUCTURE_TYPE_SEMAPHORE_CREATE_INFO};
  CALL(vkCreateSemaphore(device, &sem_info, NULL, &image_available));
  VkFenceCreateInfo fence_info = {.sType = VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
  CALL(vkCreateFence(device, &fence_info, NULL, &finished));

  const uint64_t wait_ns = 5000000000ULL;
  uint32_t index;
  CALL(vkAcquireNextImageKHR(device, swapchain, wait_ns, image_available,
                             VK_NULL_HANDLE, &index));
  VkCommandBufferBeginInfo begin_info = {
      .sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO,
      .flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT,
  };
  CALL(vkBeginCommandBuffer(cmd, &begin_info));
  VkImageMemoryBarrier barrier = {
      .sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER,
      .oldLayout = VK_IMAGE_LAYOUT_UNDEFINED,
      .newLayout = VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
      .srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
      .dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
      .dstAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT,
      .image = images[index],
      .subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1},
  };
  vkCmdPipelineBarrier(cmd, VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT,
                       VK_PIPELINE_STAGE_TRANSFER_BIT, 0, 0, NULL, 0, NULL, 1,
                       &barrier);
  const VkClearColorValue clear = {.float32 = {0, 1, 0, 1}};
  vkCmdClearColorImage(cmd, images[index], barrier.newLayout, &clear, 1,
                       &barrier.subresourceRange);
  barrier.oldLayout = barrier.newLayout;
  barrier.newLayout = VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL;
  barrier.srcAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT;
  barrier.dstAccessMask = VK_ACCESS_TRANSFER_READ_BIT;
  vkCmdPipelineBarrier(cmd, VK_PIPELINE_STAGE_TRANSFER_BIT,
                       VK_PIPELINE_STAGE_TRANSFER_BIT, 0, 0, NULL, 0, NULL, 1,
                       &barrier);
  const VkBufferImageCopy region = {
      .imageSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1},
      .imageExtent = {extent.width, extent.height, 1},
  };
  vkCmdCopyImageToBuffer(cmd, images[index], barrier.newLayout, buffer, 1,
                         &region);
  barrier.oldLayout = barrier.newLayout;
  barrier.newLayout = VK_IMAGE_LAYOUT_PRESENT_SRC_KHR;
  barrier.srcAccessMask = VK_ACCESS_TRANSFER_READ_BIT;
  barrier.dstAccessMask = 0;
  VkBufferMemoryBarrier readback = {
      .sType = VK_STRUCTURE_TYPE_BUFFER_MEMORY_BARRIER,
      .srcAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT,
      .dstAccessMask = VK_ACCESS_HOST_READ_BIT,
      .srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
      .dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
      .buffer = buffer,
      .size = VK_WHOLE_SIZE,
  };
  vkCmdPipelineBarrier(
      cmd, VK_PIPELINE_STAGE_TRANSFER_BIT,
      VK_PIPELINE_STAGE_HOST_BIT | VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT, 0, 0,
      NULL, 1, &readback, 1, &barrier);
  CALL(vkEndCommandBuffer(cmd));

  VkPipelineStageFlags wait_stage = VK_PIPELINE_STAGE_TRANSFER_BIT;
  VkSubmitInfo submit = {
      .sType = VK_STRUCTURE_TYPE_SUBMIT_INFO,
      .waitSemaphoreCount = 1,
      .pWaitSemaphores = &image_available,
      .pWaitDstStageMask = &wait_stage,
      .commandBufferCount = 1,
      .pCommandBuffers = &cmd,
  };
  CALL(vkQueueSubmit(queue, 1, &submit, finished));
  CALL(vkWaitForFences(device, 1, &finished, VK_TRUE, wait_ns));
  CALL(vkMapMemory(device, memory, 0, VK_WHOLE_SIZE, 0, &mapped));
  const uint8_t expected[] = {0, 255, 0, 255};
  for (VkDeviceSize pixel = 0; pixel < buffer_info.size;
       pixel += sizeof(expected)) {
    CHECK(
        memcmp((const uint8_t*)mapped + pixel, expected, sizeof(expected)) == 0,
        "Vulkan pixel readback");
  }
  VkPresentInfoKHR present = {
      .sType = VK_STRUCTURE_TYPE_PRESENT_INFO_KHR,
      .swapchainCount = 1,
      .pSwapchains = &swapchain,
      .pImageIndices = &index,
  };
  CALL(present_image(queue, &present));

cleanup:
  if (device) vkDeviceWaitIdle(device);
  if (mapped) vkUnmapMemory(device, memory);
  if (finished) vkDestroyFence(device, finished, NULL);
  if (image_available) vkDestroySemaphore(device, image_available, NULL);
  if (cmd) vkFreeCommandBuffers(device, pool, 1, &cmd);
  if (pool) vkDestroyCommandPool(device, pool, NULL);
  if (buffer) vkDestroyBuffer(device, buffer, NULL);
  if (memory) vkFreeMemory(device, memory, NULL);
  if (swapchain) vkDestroySwapchainKHR(device, swapchain, NULL);
  if (device) vkDestroyDevice(device, NULL);
  if (surface) vkDestroySurfaceKHR(instance, surface, NULL);
  if (instance) vkDestroyInstance(instance, NULL);
  if (window) ANativeWindow_release(window);
  free(images);
  free(formats);
  free(families);
  if (failure) {
    snprintf(report, sizeof(report),
             "RESULT=FAIL step=%s VkResult=%d gpu=%s version=0x%x subgroup=%u",
             failure, result, properties.properties.deviceName,
             properties.properties.apiVersion, subgroup.subgroupSize);
  } else {
    snprintf(
        report, sizeof(report),
        "RESULT=PASS gpu=%s api=%u.%u pixels=%ux%u rgba=00ff00ff present=1",
        properties.properties.deviceName,
        VK_API_VERSION_MAJOR(properties.properties.apiVersion),
        VK_API_VERSION_MINOR(properties.properties.apiVersion), extent.width,
        extent.height);
  }
  return (*env)->NewStringUTF(env, report);
}
