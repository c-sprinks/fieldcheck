/* SPDX-License-Identifier: GPL-3.0-only */
/* Copyright (C) 2026 Chris Sprinkles */
/*
 * Opens the Network or Cameras part as the ordinary user with three network capabilities and no root:
 *
 *     start network | cameras
 *
 * CAP_NET_RAW           listen on the cable, send ARP
 * CAP_NET_ADMIN         borrow an address, set a route
 * CAP_NET_BIND_SERVICE  the web page on port 80, handing out addresses
 *
 * The file carries the capabilities and only group netdev may run it. It starts one fixed program and
 * drops the caller's environment: PYTHONPATH and the like would let any program borrow these capabilities.
 */
#include <linux/capability.h>
#include <pwd.h>
#include <stdio.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/syscall.h>
#include <unistd.h>

#define PYTHON "/usr/bin/python3"
#define APP "/usr/share/fieldcheck"
#define COUNT(a) (sizeof(a) / sizeof((a)[0]))

static const int needed[] = {CAP_NET_RAW, CAP_NET_ADMIN, CAP_NET_BIND_SERVICE};

static int raise_capabilities(void)
{
    unsigned bits = 0;
    for (size_t i = 0; i < COUNT(needed); i++)
        bits |= 1u << needed[i];

    struct __user_cap_header_struct header = {_LINUX_CAPABILITY_VERSION_3, 0};
    struct __user_cap_data_struct data[2] = {{bits, bits, bits}, {0, 0, 0}};
    if (syscall(SYS_capset, &header, data))
        return -1;

    for (size_t i = 0; i < COUNT(needed); i++)
        if (prctl(PR_CAP_AMBIENT, PR_CAP_AMBIENT_RAISE, needed[i], 0, 0))
            return -1;
    return 0;
}

int main(int argc, char **argv)
{
    const char *part = NULL;
    if (argc == 2 && !strcmp(argv[1], "network"))
        part = "network";
    else if (argc == 2 && !strcmp(argv[1], "cameras"))
        part = "cameras";
    if (!part) {
        fputs("usage: start network | cameras\n", stderr);
        return 2;
    }

    struct passwd *me = getpwuid(getuid());
    if (!me || getuid() == 0) {
        fputs("Run Field Check as an ordinary user.\n", stderr);
        return 1;
    }

    char home[512], user[128], logname[128], runtime[64];
    snprintf(home, sizeof home, "HOME=%s", me->pw_dir);
    snprintf(user, sizeof user, "USER=%s", me->pw_name);
    snprintf(logname, sizeof logname, "LOGNAME=%s", me->pw_name);
    snprintf(runtime, sizeof runtime, "XDG_RUNTIME_DIR=/run/user/%u", getuid());
    char *env[] = {home, user, logname, runtime, "LANG=C.UTF-8", "PATH=/usr/sbin:/usr/bin:/sbin:/bin", NULL};

    if (raise_capabilities() == 0)
        execle(PYTHON, "python3", "-I", "-B", APP, part, NULL, env);

    prctl(PR_CAP_AMBIENT, PR_CAP_AMBIENT_CLEAR_ALL, 0, 0, 0);
    execle(PYTHON, "python3", "-I", "-B", APP, "front", "--problem",
           "No network permission. Install Field Check again.", NULL, env);
    perror(PYTHON);
    return 1;
}
