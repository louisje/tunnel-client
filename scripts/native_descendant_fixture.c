#include <unistd.h>
#include <signal.h>
#include <stdio.h>
#include <fcntl.h>
int main(void){
 int fds[2];char c;
 if(pipe(fds))return 2;
 pid_t p=fork();
 if(p<0)return 2;
 if(p==0){close(fds[0]);puts("DESCENDANT READY");fflush(stdout);if(write(fds[1],"x",1)!=1)_exit(3);close(fds[1]);for(;;)pause();}
 close(fds[1]);if(read(fds[0],&c,1)!=1)return 3;close(fds[0]);
 puts("LEADER READY");fflush(stdout);
 while(access("/tmp/release",F_OK))usleep(1000);
 puts("LEADER EXIT");fflush(stdout);return 0;
}
