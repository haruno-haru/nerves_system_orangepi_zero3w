#define _POSIX_C_SOURCE 200809L
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES2/gl2.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define WIDTH 64
#define HEIGHT 64

static void timed_out(int signal_number)
{
    static const char message[] = "FAIL: GPU smoke test exceeded 20 seconds\n";
    (void)signal_number;
    (void)write(STDERR_FILENO, message, sizeof(message) - 1);
    _exit(124);
}

static int has_extension(const char *extensions, const char *name)
{
    const char *found;
    size_t length = strlen(name);
    if (!extensions)
        return 0;
    for (found = extensions; (found = strstr(found, name)); found += length) {
        if ((found == extensions || found[-1] == ' ') &&
            (found[length] == ' ' || found[length] == '\0'))
            return 1;
    }
    return 0;
}

static int hardware_renderer(const char *renderer, const char *vendor)
{
    if (!renderer || !vendor)
        return 0;
    if (strstr(renderer, "llvmpipe") || strstr(renderer, "softpipe") ||
        strstr(renderer, "swrast") || strstr(renderer, "SwiftShader") ||
        strstr(renderer, "Software") || strstr(renderer, "software"))
        return 0;
    return strstr(renderer, "PowerVR") && strstr(vendor, "Imagination");
}

static EGLDisplay display_for(const char *platform, const char *render_node)
{
    const char *extensions = eglQueryString(EGL_NO_DISPLAY, EGL_EXTENSIONS);
    PFNEGLGETPLATFORMDISPLAYEXTPROC get_display =
        (PFNEGLGETPLATFORMDISPLAYEXTPROC)eglGetProcAddress("eglGetPlatformDisplayEXT");
    if (!get_display) {
        fprintf(stderr, "FAIL: EGL platform display entry point unavailable\n");
        return EGL_NO_DISPLAY;
    }
    if (!strcmp(platform, "surfaceless")) {
        if (!has_extension(extensions, "EGL_MESA_platform_surfaceless")) {
            fprintf(stderr, "FAIL: EGL_MESA_platform_surfaceless unavailable\n");
            return EGL_NO_DISPLAY;
        }
        return get_display(EGL_PLATFORM_SURFACELESS_MESA, NULL, NULL);
    }
    if (!has_extension(extensions, "EGL_EXT_platform_device") ||
        !has_extension(extensions, "EGL_EXT_device_enumeration")) {
        fprintf(stderr, "FAIL: EGL device platform/enumeration unavailable\n");
        return EGL_NO_DISPLAY;
    }
    PFNEGLQUERYDEVICESEXTPROC query_devices =
        (PFNEGLQUERYDEVICESEXTPROC)eglGetProcAddress("eglQueryDevicesEXT");
    PFNEGLQUERYDEVICESTRINGEXTPROC query_device =
        (PFNEGLQUERYDEVICESTRINGEXTPROC)eglGetProcAddress("eglQueryDeviceStringEXT");
    EGLDeviceEXT devices[16];
    EGLint count = 0;
    if (!query_devices || !query_device ||
        !query_devices(16, devices, &count) || count < 0 || count > 16) {
        fprintf(stderr, "FAIL: EGL device enumeration failed\n");
        return EGL_NO_DISPLAY;
    }
    for (EGLint i = 0; i < count; ++i) {
        const char *device_extensions = query_device(devices[i], EGL_EXTENSIONS);
        if (has_extension(device_extensions, "EGL_MESA_device_software") ||
            !has_extension(device_extensions, "EGL_EXT_device_drm_render_node"))
            continue;
        const char *node = query_device(devices[i], EGL_DRM_RENDER_NODE_FILE_EXT);
        if (node && !strcmp(node, render_node)) {
            printf("EGL device render node: %s\n", node);
            return get_display(EGL_PLATFORM_DEVICE_EXT, devices[i], NULL);
        }
    }
    fprintf(stderr, "FAIL: no hardware EGL device for %.200s\n", render_node);
    return EGL_NO_DISPLAY;
}

static GLuint compile_shader(GLenum type, const char *source)
{
    GLuint shader = glCreateShader(type);
    GLint compiled = GL_FALSE;
    glShaderSource(shader, 1, &source, NULL);
    glCompileShader(shader);
    glGetShaderiv(shader, GL_COMPILE_STATUS, &compiled);
    if (compiled != GL_TRUE) {
        char log[1024] = {0};
        glGetShaderInfoLog(shader, sizeof(log), NULL, log);
        fprintf(stderr, "FAIL: shader compilation: %.1023s\n", log);
        glDeleteShader(shader);
        return 0;
    }
    return shader;
}

int main(int argc, char **argv)
{
    const char *platform = argc > 1 ? argv[1] : "device";
    const char *render_node = argc > 2 ? argv[2] : "/dev/dri/renderD128";
    if (argc > 3 || (strcmp(platform, "device") && strcmp(platform, "surfaceless")) ||
        (!strcmp(platform, "surfaceless") && argc > 2)) {
        fprintf(stderr, "Usage: %s [device [render-node] | surfaceless]\n", argv[0]);
        return 2;
    }
    struct sigaction action = {.sa_handler = timed_out};
    sigemptyset(&action.sa_mask);
    if (sigaction(SIGALRM, &action, NULL))
        return 1;
    alarm(20);
    setvbuf(stdout, NULL, _IOLBF, 0);
    EGLDisplay display = EGL_NO_DISPLAY;
    EGLSurface surface = EGL_NO_SURFACE;
    EGLContext context = EGL_NO_CONTEXT;
    GLuint vertex = 0, fragment = 0, program = 0, texture = 0, framebuffer = 0;
    int initialized = 0, current = 0, result = 1;
    display = display_for(platform, render_node);
    if (display == EGL_NO_DISPLAY)
        goto done;
    EGLint major, minor;
    if (!eglInitialize(display, &major, &minor))
        goto egl_failure;
    initialized = 1;
    const char *egl_vendor = eglQueryString(display, EGL_VENDOR);
    printf("EGL %d.%d, vendor: %.160s, platform: %s\n", major, minor,
           egl_vendor ? egl_vendor : "(null)", platform);
    const EGLint config_attributes[] = {
        EGL_SURFACE_TYPE, EGL_PBUFFER_BIT, EGL_RENDERABLE_TYPE, EGL_OPENGL_ES2_BIT,
        EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8, EGL_ALPHA_SIZE, 8,
        EGL_NONE
    };
    EGLConfig config;
    EGLint count = 0;
    if (!eglBindAPI(EGL_OPENGL_ES_API) ||
        !eglChooseConfig(display, config_attributes, &config, 1, &count))
        goto egl_failure;
    if (count != 1) {
        fprintf(stderr, "FAIL: no RGBA8 GLES2 pbuffer EGL configuration\n");
        goto done;
    }
    const EGLint surface_attributes[] = {EGL_WIDTH, WIDTH, EGL_HEIGHT, HEIGHT, EGL_NONE};
    surface = eglCreatePbufferSurface(display, config, surface_attributes);
    const EGLint context_attributes[] = {EGL_CONTEXT_CLIENT_VERSION, 2, EGL_NONE};
    context = eglCreateContext(display, config, EGL_NO_CONTEXT, context_attributes);
    if (surface == EGL_NO_SURFACE || context == EGL_NO_CONTEXT ||
        !eglMakeCurrent(display, surface, surface, context))
        goto egl_failure;
    current = 1;
    const char *renderer = (const char *)glGetString(GL_RENDERER);
    const char *vendor = (const char *)glGetString(GL_VENDOR);
    const char *version = (const char *)glGetString(GL_VERSION);
    printf("GL vendor: %.160s\nGL renderer: %.160s\nGL version: %.160s\n",
           vendor ? vendor : "(null)", renderer ? renderer : "(null)",
           version ? version : "(null)");
    if (!hardware_renderer(renderer, vendor)) {
        fprintf(stderr, "FAIL: expected the board's Imagination PowerVR hardware renderer\n");
        goto done;
    }
    const char *vertex_source =
        "attribute vec2 position;\n"
        "void main() { gl_Position = vec4(position, 0.0, 1.0); }\n";
    const char *fragment_source =
        "precision mediump float;\n"
        "void main() {\n"
        "  vec2 quadrant = floor(gl_FragCoord.xy / 32.0);\n"
        "  gl_FragColor = vec4(quadrant.x, quadrant.y, 1.0 - quadrant.x, 1.0);\n"
        "}\n";
    vertex = compile_shader(GL_VERTEX_SHADER, vertex_source);
    fragment = compile_shader(GL_FRAGMENT_SHADER, fragment_source);
    if (!vertex || !fragment)
        goto done;
    program = glCreateProgram();
    glAttachShader(program, vertex);
    glAttachShader(program, fragment);
    glBindAttribLocation(program, 0, "position");
    glLinkProgram(program);
    GLint linked = GL_FALSE;
    glGetProgramiv(program, GL_LINK_STATUS, &linked);
    if (linked != GL_TRUE) {
        char log[1024] = {0};
        glGetProgramInfoLog(program, sizeof(log), NULL, log);
        fprintf(stderr, "FAIL: shader link: %.1023s\n", log);
        goto done;
    }
    glGenTextures(1, &texture);
    glBindTexture(GL_TEXTURE_2D, texture);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_NEAREST);
    glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, WIDTH, HEIGHT, 0, GL_RGBA, GL_UNSIGNED_BYTE, NULL);
    glGenFramebuffers(1, &framebuffer);
    glBindFramebuffer(GL_FRAMEBUFFER, framebuffer);
    glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, texture, 0);
    if (glCheckFramebufferStatus(GL_FRAMEBUFFER) != GL_FRAMEBUFFER_COMPLETE) {
        fprintf(stderr, "FAIL: incomplete offscreen framebuffer\n");
        goto done;
    }
    glViewport(0, 0, WIDTH, HEIGHT);
    glDisable(GL_DITHER);
    glClearColor(0.5f, 0.5f, 0.5f, 0.0f);
    glClear(GL_COLOR_BUFFER_BIT);
    glUseProgram(program);
    const GLfloat positions[] = {-1, -1, 1, -1, -1, 1, 1, 1};
    glVertexAttribPointer(0, 2, GL_FLOAT, GL_FALSE, 0, positions);
    glEnableVertexAttribArray(0);
    glDrawArrays(GL_TRIANGLE_STRIP, 0, 4);
    glFinish();
    unsigned char pixels[WIDTH * HEIGHT * 4];
    memset(pixels, 0x7f, sizeof(pixels));
    glReadPixels(0, 0, WIDTH, HEIGHT, GL_RGBA, GL_UNSIGNED_BYTE, pixels);
    GLenum error = glGetError();
    if (error != GL_NO_ERROR) {
        fprintf(stderr, "FAIL: rendering/readback GL error 0x%x\n", error);
        goto done;
    }
    unsigned mismatches = 0;
    for (unsigned y = 0; y < HEIGHT; ++y) {
        for (unsigned x = 0; x < WIDTH; ++x) {
            const unsigned char expected[] = {x >= WIDTH / 2 ? 255 : 0,
                y >= HEIGHT / 2 ? 255 : 0, x < WIDTH / 2 ? 255 : 0, 255};
            const unsigned char *pixel = pixels + (y * WIDTH + x) * 4;
            if (memcmp(pixel, expected, sizeof(expected)))
                ++mismatches;
            if ((x == 16 || x == 48) && (y == 16 || y == 48))
                printf("pixel[%u,%u]=%u,%u,%u,%u\n", x, y,
                       pixel[0], pixel[1], pixel[2], pixel[3]);
        }
    }
    if (mismatches) {
        fprintf(stderr, "FAIL: %u of %u pixels differ from the shader reference\n",
                mismatches, WIDTH * HEIGHT);
        goto done;
    }
    printf("PASS: hardware GLES2 shader rendered and verified all %u RGBA pixels\n", WIDTH * HEIGHT);
    result = 0;
    goto done;

egl_failure:
    fprintf(stderr, "FAIL: EGL setup error 0x%x\n", eglGetError());
done:
    if (current) {
        glDeleteFramebuffers(1, &framebuffer);
        glDeleteTextures(1, &texture);
        if (program) glDeleteProgram(program);
        if (vertex) glDeleteShader(vertex);
        if (fragment) glDeleteShader(fragment);
        eglMakeCurrent(display, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT);
    }
    if (context != EGL_NO_CONTEXT) eglDestroyContext(display, context);
    if (surface != EGL_NO_SURFACE) eglDestroySurface(display, surface);
    if (initialized) eglTerminate(display);
    alarm(0);
    return result;
}
