#include <unistd.h>
#include <stdio.h>
#include <sys/wait.h>
int main(int argc, char **argv) {
    if (argc < 4) { fprintf(stderr, "usage: tdnan <ssl> <binary> <dat>\n"); return 2; }
    pid_t p = fork();
    if (p == 0) {
        char *args[] = {argv[1], argv[2], argv[3], NULL};
        execv(argv[1], args);
        _exit(127);
    }
    int st = 0;
    waitpid(p, &st, 0);
    fprintf(stderr, "[wrapper] child exit status %d (signal %d)\n",
            WIFEXITED(st) ? WEXITSTATUS(st) : -1, WIFSIGNALED(st) ? WTERMSIG(st) : 0);
    return 0;
}
