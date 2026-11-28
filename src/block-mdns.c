/*
 * block-mdns.so -- LD_PRELOAD shim that stops tdcn from running its own
 * mDNS responder.
 *
 * tdcn (closed binary, mdns-sd crate) advertises _tidalconnect._tcp with a
 * TXT record that lacks ve/mn/ca, which crashes the Android Tidal app's
 * device picker (pulpier/tidal-connect-hifiberry#6). tdcn has no option to
 * turn its responder off, so this shim makes any attempt by the process to
 * bind a UDP socket to port 5353 fail with EADDRINUSE. mdns-sd's daemon
 * thread then gives up and tdcn carries on without it; tdcn-mdns.service
 * publishes a complete record through avahi instead.
 *
 * Only UDP binds to port 5353 are refused. Every other bind() goes straight
 * to libc. Remove this file once tdcn advertises a complete TXT record.
 * See docs/mdns-crash-investigation.md.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <netinet/in.h>
#include <sys/socket.h>

#define MDNS_PORT 5353

typedef int (*bind_fn)(int, const struct sockaddr *, socklen_t);

static int is_udp(int fd)
{
    int type = 0;
    socklen_t len = sizeof(type);
    return getsockopt(fd, SOL_SOCKET, SO_TYPE, &type, &len) == 0 && type == SOCK_DGRAM;
}

int bind(int fd, const struct sockaddr *addr, socklen_t len)
{
    static bind_fn real_bind;
    if (!real_bind)
        real_bind = (bind_fn)dlsym(RTLD_NEXT, "bind");
    if (!real_bind) {
        errno = ENOSYS;
        return -1;
    }

    if (addr) {
        in_port_t port = 0;
        if (addr->sa_family == AF_INET && len >= (socklen_t)sizeof(struct sockaddr_in))
            port = ((const struct sockaddr_in *)addr)->sin_port;
        else if (addr->sa_family == AF_INET6 && len >= (socklen_t)sizeof(struct sockaddr_in6))
            port = ((const struct sockaddr_in6 *)addr)->sin6_port;
        if (port == htons(MDNS_PORT) && is_udp(fd)) {
            errno = EADDRINUSE;
            return -1;
        }
    }
    return real_bind(fd, addr, len);
}
