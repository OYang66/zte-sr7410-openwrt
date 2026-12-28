/* SPDX-License-Identifier: GPL-2.0-only
 * Compile the complete production native tool, redirecting every /dev,/proc,/sys
 * path to a private fixture. This never calls the host kernel MTD interface. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <unistd.h>
static const char *fixture_root;
static unsigned int fixture_writable, fixture_erases, fixture_writes;
static char fixture_path[4096];
static const char *map_path(const char *p) {
    if (!strcmp(p,"/proc/mtd")) snprintf(fixture_path,sizeof(fixture_path),"%s/proc_mtd",fixture_root);
    else if (!strcmp(p,"/proc/zte/verinfo/versionstates")) snprintf(fixture_path,sizeof(fixture_path),"%s/versionstates",fixture_root);
    else if (!strcmp(p,"/dev/mtd6") || !strcmp(p,"/dev/mtd7")) snprintf(fixture_path,sizeof(fixture_path),"%s/%s",fixture_root,p+5);
    else if (!strncmp(p,"/dev/",5) || !strncmp(p,"/proc/",6) || !strncmp(p,"/sys/",5)) { errno=EPERM; return NULL; }
    else return p;
    return fixture_path;
}
static int fixture_open(const char *p,int flags,...) {
    mode_t mode=0600;
    if(flags&O_CREAT) { va_list ap;va_start(ap,flags);mode=va_arg(ap,int);va_end(ap); }
    if(!strncmp(p,"/dev/",5) && (flags&O_ACCMODE)!=O_RDONLY) {
        fixture_writable++;
        if(strcmp(p,"/dev/mtd7")) { errno=EPERM;return -1; }
        if(getenv("FIXTURE_B_CHANGED")) {
            char race_path[4096];snprintf(race_path,sizeof(race_path),"%s/mtd7",fixture_root);
            FILE *f=fopen(race_path,"r+b");if(!f)abort();int value=fgetc(f);rewind(f);fputc(value^1,f);fclose(f);
        }
    }
    const char *mapped=map_path(p); return mapped?open(mapped,flags,mode):-1;
}
static FILE *fixture_fopen(const char *p,const char *mode) { const char *mapped=map_path(p);return mapped?fopen(mapped,mode):NULL; }
static int fixture_ioctl(int fd,unsigned long request,void *arg);
static ssize_t fixture_pwrite(int fd,const void *p,size_t n,off_t o) { fixture_writes++;return pwrite(fd,p,n,o); }
#define open fixture_open
#define fopen fixture_fopen
#define ioctl fixture_ioctl
#define pwrite fixture_pwrite
#define main native_main
#include "@NATIVE_SOURCE@"
#undef main
#undef open
#undef fopen
#undef ioctl
#undef pwrite
static int fixture_ioctl(int fd,unsigned long request,void *arg) {
    (void)fd;
    if(request==MEMGETINFO) { struct mtd_info_user *m=arg;memset(m,0,sizeof(*m));m->size=0x5000000;m->erasesize=0x20000;m->writesize=2048;return 0; }
    if(request==MEMGETBADBLOCK) return 0;
    if(request==MEMERASE) { fixture_erases++;errno=EPERM;return -1; }
    errno=EPERM;return -1;
}
int main(int argc,char **argv) {
    if(argc<3) return 2;
    fixture_root=argv[1];
    int rc=native_main(argc-1,argv+1);
    fprintf(stderr,"FIXTURE_COUNTERS:%u,%u,%u\n",fixture_writable,fixture_erases,fixture_writes);
    return rc;
}
