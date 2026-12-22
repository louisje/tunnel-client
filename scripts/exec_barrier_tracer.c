#define _GNU_SOURCE
#include <sys/ptrace.h>
#include <sys/wait.h>
#include <sys/stat.h>
#include <unistd.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
int main(int argc,char **argv){
 if(argc<4)return 2;
 const char *target=argv[1],*ready=argv[2];
 pid_t root=fork();
 if(root<0)return 2;
 if(!root){if(ptrace(PTRACE_TRACEME,0,0,0)<0)_exit(3);raise(SIGSTOP);execvp(argv[3],argv+3);_exit(4);}
 int status;
 if(waitpid(root,&status,0)!=root||!WIFSTOPPED(status))return 5;
 if(ptrace(PTRACE_SETOPTIONS,root,0,PTRACE_O_TRACEEXEC|PTRACE_O_TRACEFORK|PTRACE_O_TRACEVFORK|PTRACE_O_TRACECLONE|PTRACE_O_EXITKILL)<0)return 6;
 if(ptrace(PTRACE_CONT,root,0,0)<0)return 7;
 for(;;){
  pid_t p=waitpid(-1,&status,__WALL);
  if(p<0){if(errno==EINTR)continue;return 8;}
  if(!WIFSTOPPED(status))continue;
  unsigned event=(unsigned)status>>16;
  if(event==PTRACE_EVENT_EXEC){
   char path[64],exe[4096];snprintf(path,sizeof(path),"/proc/%d/exe",p);
   ssize_t n=readlink(path,exe,sizeof(exe)-1);
   if(n>=0){exe[n]=0;if(!strcmp(exe,target)){
    FILE *f=fopen(ready,"w");if(!f)return 9;
    fprintf(f,"%d %s\n",p,exe);if(fclose(f))return 10;
    for(;;)pause();
   }}
  }
  int sig=WSTOPSIG(status);
  if(ptrace(PTRACE_CONT,p,0,(event||sig==SIGSTOP||sig==SIGTRAP)?0:sig)<0&&errno!=ESRCH)return 11;
 }
}
