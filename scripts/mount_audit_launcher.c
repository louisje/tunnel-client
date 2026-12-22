#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/vfs.h>
#include <linux/magic.h>
#include <sys/sysmacros.h>
static int has(const char *opts,const char *key) {
 size_t n=strlen(key); const char *p=opts;
 while(p && *p){if(!strncmp(p,key,n)&&(p[n]==','||p[n]==0))return 1;p=strchr(p,',');if(p)p++;}
 return 0;
}
static int device(const char *p) {
 struct stat s; unsigned int m;
 if(!strcmp(p,"/dev/null"))m=3;
 else if(!strcmp(p,"/dev/zero"))m=5;
 else if(!strcmp(p,"/dev/random"))m=8;
 else if(!strcmp(p,"/dev/urandom"))m=9;
 else return 0;
 return !stat(p,&s)&&S_ISCHR(s.st_mode)&&major(s.st_rdev)==1&&minor(s.st_rdev)==m;
}
int main(int argc,char **argv) {
 FILE *f=fopen("/proc/self/mountinfo","r"); char *line=NULL;size_t cap=0;
 int root=0,proc=0,tmp=0,ok=1,work=0,deps=0,closure=0,lib=0,launcher=0,policy=0,metadata=0,src=0,go=0,modules=0;struct stat scratch; unsigned devices=0; int root_count=0,proc_count=0;
 if(argc<3||!f||stat("/tmp",&scratch))return 125;
 int dependency=!strcmp(argv[1],"dependency");
 int disk=!strcmp(argv[1],"build-disk");
 int build=disk||!strcmp(argv[1],"build");
 int disk_count=0;
 if(!dependency&&!build&&strcmp(argv[1],"historical"))return 125;
 while(getline(&line,&cap,f)>0){
  char *save,*p=strtok_r(line," ",&save),*path=NULL,*opts=NULL;
  for(int i=1;p&&i<=6;i++,p=strtok_r(NULL," ",&save)){if(i==5)path=p;if(i==6)opts=p;}
  if(!path||!opts){ok=0;break;}
  if(!strcmp(path,"/")){root=has(opts,"ro");root_count++;}
  if(!strcmp(path,"/proc")){proc=has(opts,"ro");proc_count++;}
  if(build&&has(opts,"ro")){
   if(!strcmp(path,"/src"))src++;
   else if(!strcmp(path,"/go"))go++;
   else if(!strcmp(path,"/modules"))modules++;
   else if(!strcmp(path,"/audit-launcher"))launcher++;
   else if(strcmp(path,"/")&&strcmp(path,"/proc")){ok=0;break;}
   continue;
  }
  if(has(opts,"ro")){
   if(!strcmp(path,"/closure"))closure++;
   if(!strcmp(path,"/lib"))lib++;
   if(!strcmp(path,"/audit-launcher"))launcher++;
   if(!strcmp(path,"/policy/go/telemetry/mode"))policy++;
   if(!strcmp(path,"/tmp/.cache/pnpm"))metadata++;
   if(strcmp(path,"/")&&strcmp(path,"/proc")&&strcmp(path,"/closure")&&strcmp(path,"/lib")&&strcmp(path,"/audit-launcher")&&strcmp(path,"/policy/go/telemetry/mode")&&strcmp(path,"/tmp/.cache/pnpm")){ok=0;break;}
   continue;
  }
  if(!strncmp(path,"/dev/",5)){if(!device(path)){ok=0;break;}
   if(build){
    unsigned bit=!strcmp(path,"/dev/null")?1:!strcmp(path,"/dev/zero")?2:!strcmp(path,"/dev/random")?4:8;
    if(devices&bit){ok=0;break;}devices|=bit;
   }
   continue;}
  if(disk&&!strcmp(path,"/scratch")){
   struct stat s;struct statvfs v;struct statfs fs;
   if(stat(path,&s)||statvfs(path,&v)||statfs(path,&fs)||fs.f_type!=EXT4_SUPER_MAGIC||
      s.st_dev==scratch.st_dev||!v.f_frsize||v.f_blocks>805306368UL/v.f_frsize||
      !has(opts,"nodev")||!has(opts,"nosuid")||!has(opts,"noexec")||!has(opts,"rw")){ok=0;break;}
   disk_count++;continue;
  }
  if(!strcmp(path,"/tmp")||!strcmp(path,"/work")||(!build&&!strcmp(path,"/deps"))){
   struct stat s;struct statvfs v;struct statfs fs;
   if(stat(path,&s)||statvfs(path,&v)||statfs(path,&fs)||fs.f_type!=TMPFS_MAGIC||v.f_files>65536||!v.f_frsize||s.st_dev!=scratch.st_dev||!has(opts,"nodev")||!has(opts,"nosuid")||!has(opts,"noexec")||v.f_blocks>268435456UL/v.f_frsize){ok=0;break;}
   if(!strcmp(path,"/tmp"))tmp=build?tmp+1:1;
   if(!strcmp(path,"/work"))work=build?work+1:1;
   if(!strcmp(path,"/deps"))deps=1;
  }else{ok=0;break;}
 }
 if(ferror(f))ok=0;
 free(line);fclose(f);
 if(!ok||(disk&&disk_count!=1)||!root||!proc||!tmp|| (build ? (root_count!=1||proc_count!=1||tmp!=1||devices!=15||work!=1||deps||src!=1||go!=1||modules!=1||launcher!=1) : (work!=dependency||deps!=dependency||closure!=1||lib!=1||launcher!=1||policy!=1||metadata!=dependency))){fputs("mount audit denied\n",stderr);
  if(disk){FILE *diagnostic=fopen("/proc/self/mountinfo","r");char *entry=NULL;size_t size=0;
   if(diagnostic){while(getline(&entry,&size,diagnostic)>0)fputs(entry,stderr);free(entry);fclose(diagnostic);}}
  return 125;}
 execv(argv[2],argv+2);perror("execv");return 126;
}
