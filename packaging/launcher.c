// 原生啟動器（Mach-O）：讓 App 可以用 Developer ID 簽署並通過 Apple 公證。
// 它只做一件事：執行 Contents/Resources/launcher.sh。
#include <limits.h>
#include <libgen.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

int main(void) {
    char exe[PATH_MAX], real[PATH_MAX], script[PATH_MAX];
    uint32_t size = sizeof(exe);
    if (_NSGetExecutablePath(exe, &size) != 0 || !realpath(exe, real)) return 1;
    snprintf(script, sizeof(script), "%s/../Resources/launcher.sh", dirname(real));
    char *args[] = {"/bin/bash", script, NULL};
    execv("/bin/bash", args);
    perror("execv");
    return 1;
}
