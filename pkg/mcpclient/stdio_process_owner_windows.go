//go:build windows

package mcpclient

import (
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"runtime"
	"sort"
	"strings"
	"sync"
	"syscall"
	"time"
	"unsafe"

	"golang.org/x/sys/windows"
)

type accounting struct {
	TotalUserTime, TotalKernelTime, ThisPeriodTotalUserTime, ThisPeriodTotalKernelTime int64
	TotalPageFaultCount, TotalProcesses, ActiveProcesses, TotalTerminatedProcesses     uint32
}

type windowsJobProcess struct {
	job        windows.Handle
	process    windows.Handle
	pid        int
	thread     windows.Handle
	Stdin      *os.File
	Stdout     *os.File
	Stderr     *os.File
	opMu       sync.RWMutex
	closed     bool
	closeErr   error
	unassigned bool
}

func startWindowsJobProcess(cmd *exec.Cmd) (*windowsJobProcess, error) {
	return startWithAssign(cmd, windows.AssignProcessToJobObject, false)
}

func startWindowsJobProcessForTest(cmd *exec.Cmd) (*windowsJobProcess, error) {
	return startWithAssign(cmd, windows.AssignProcessToJobObject, true)
}

func startWithAssign(cmd *exec.Cmd, assign func(windows.Handle, windows.Handle) error, captureStderr bool) (*windowsJobProcess, error) {
	if cmd == nil || len(cmd.Args) == 0 {
		return nil, errors.New("command and argv are required")
	}
	if cmd.Err != nil {
		return nil, fmt.Errorf("resolve command: %w", cmd.Err)
	}
	app := cmd.Path
	if app == "" {
		var err error
		app, err = exec.LookPath(cmd.Args[0])
		if err != nil {
			return nil, err
		}
	}
	envBlock, err := makeEnvironmentBlock(cmd.Environ())
	if err != nil {
		return nil, fmt.Errorf("build child environment: %w", err)
	}
	job, err := createJob()
	if err != nil {
		return nil, fmt.Errorf("create Job Object: %w", err)
	}
	childStdin, parentStdin, err := makePipe(true)
	if err != nil {
		_ = windows.CloseHandle(job)
		return nil, fmt.Errorf("create stdin pipe: %w", err)
	}
	parentStdout, childStdout, err := makePipe(false)
	if err != nil {
		closeHandles(childStdin, parentStdin, job)
		return nil, fmt.Errorf("create stdout pipe: %w", err)
	}
	var parentStderr, childStderr windows.Handle
	if captureStderr {
		parentStderr, childStderr, err = makePipe(false)
	} else {
		childStderr, err = duplicateStderrHandle(cmd.Stderr)
	}
	if err != nil {
		closeHandles(childStdin, parentStdin, parentStdout, childStdout, job)
		return nil, fmt.Errorf("prepare child stderr: %w", err)
	}
	pi, err := createSuspended(cmd, app, envBlock, childStdin, childStdout, childStderr)
	closeHandles(childStdin, childStdout, childStderr)
	if err != nil {
		closeHandles(parentStdin, parentStdout, parentStderr, job)
		return nil, fmt.Errorf("CreateProcess suspended: %w", err)
	}
	if assign == nil {
		assign = windows.AssignProcessToJobObject
	}
	if err := assign(job, pi.Process); err != nil {
		deadline := time.Now().Add(5 * time.Second)
		killErr := windows.TerminateProcess(pi.Process, 125)
		waitErr := waitDirectUntil(pi.Process, deadline)
		cause := errors.Join(fmt.Errorf("assign suspended child to Job (not resumed): %w", err), killErr, waitErr)
		if waitErr != nil {
			// Return the owner with the error so the caller can retry cleanup; do
			// not close parent pipes while direct-process death is unverified.
			return &windowsJobProcess{job: job, process: pi.Process, pid: int(pi.ProcessId), thread: pi.Thread, Stdin: os.NewFile(uintptr(parentStdin), "owner-stdin"), Stdout: os.NewFile(uintptr(parentStdout), "owner-stdout"), Stderr: capturedStderrFile(parentStderr, captureStderr), unassigned: true}, cause
		}
		closeHandles(pi.Thread, pi.Process, parentStdin, parentStdout, parentStderr, job)
		return nil, cause
	}
	if _, err := windows.ResumeThread(pi.Thread); err != nil {
		deadline := time.Now().Add(5 * time.Second)
		termErr := windows.TerminateJobObject(job, 125)
		emptyErr := waitForEmptyUntil(job, deadline)
		waitErr := waitDirectUntil(pi.Process, deadline)
		cause := errors.Join(fmt.Errorf("resume assigned child: %w", err), termErr, emptyErr, waitErr)
		if emptyErr != nil || waitErr != nil {
			return &windowsJobProcess{job: job, process: pi.Process, pid: int(pi.ProcessId), thread: pi.Thread, Stdin: os.NewFile(uintptr(parentStdin), "owner-stdin"), Stdout: os.NewFile(uintptr(parentStdout), "owner-stdout"), Stderr: capturedStderrFile(parentStderr, captureStderr)}, cause
		}
		closeHandles(pi.Thread, pi.Process, parentStdin, parentStdout, parentStderr, job)
		return nil, cause
	}
	return &windowsJobProcess{
		job: job, process: pi.Process, pid: int(pi.ProcessId), thread: pi.Thread,
		Stdin:  os.NewFile(uintptr(parentStdin), "owner-stdin"),
		Stdout: os.NewFile(uintptr(parentStdout), "owner-stdout"),
		Stderr: capturedStderrFile(parentStderr, captureStderr),
	}, nil
}

func createSuspended(cmd *exec.Cmd, app string, env []uint16, stdin, stdout, stderr windows.Handle) (windows.ProcessInformation, error) {
	app16, err := windows.UTF16PtrFromString(app)
	if err != nil {
		return windows.ProcessInformation{}, err
	}
	argv := append([]string(nil), cmd.Args...)
	if len(argv) == 0 {
		argv = []string{app}
	}
	parts := make([]string, len(argv))
	for i, arg := range argv {
		parts[i] = syscall.EscapeArg(arg)
	}
	line16, err := windows.UTF16PtrFromString(strings.Join(parts, " "))
	if err != nil {
		return windows.ProcessInformation{}, err
	}
	attrs, err := windows.NewProcThreadAttributeList(1)
	if err != nil {
		return windows.ProcessInformation{}, err
	}
	defer attrs.Delete()
	handles := []windows.Handle{stdin, stdout, stderr}
	if err := attrs.Update(windows.PROC_THREAD_ATTRIBUTE_HANDLE_LIST, unsafe.Pointer(&handles[0]), uintptr(len(handles))*unsafe.Sizeof(handles[0])); err != nil {
		return windows.ProcessInformation{}, err
	}
	var si windows.StartupInfoEx
	si.StartupInfo.Cb = uint32(unsafe.Sizeof(si))
	si.StartupInfo.Flags = windows.STARTF_USESTDHANDLES
	si.StartupInfo.StdInput, si.StartupInfo.StdOutput, si.StartupInfo.StdErr = stdin, stdout, stderr
	si.ProcThreadAttributeList = attrs.List()
	var envPtr *uint16
	if len(env) != 0 {
		envPtr = &env[0]
	}
	var dirPtr *uint16
	if cmd.Dir != "" {
		dirPtr, err = windows.UTF16PtrFromString(cmd.Dir)
		if err != nil {
			return windows.ProcessInformation{}, err
		}
	}
	var pi windows.ProcessInformation
	flags := uint32(windows.CREATE_SUSPENDED | windows.EXTENDED_STARTUPINFO_PRESENT | windows.CREATE_UNICODE_ENVIRONMENT)
	err = windows.CreateProcess(app16, line16, nil, nil, true, flags, envPtr, dirPtr, &si.StartupInfo, &pi)
	runtime.KeepAlive(app16)
	runtime.KeepAlive(line16)
	runtime.KeepAlive(env)
	runtime.KeepAlive(dirPtr)
	runtime.KeepAlive(attrs)
	runtime.KeepAlive(handles)
	runtime.KeepAlive(&si)
	return pi, err
}

func makeEnvironmentBlock(env []string) ([]uint16, error) {
	entries := append([]string(nil), env...)
	sort.SliceStable(entries, func(i, j int) bool { return strings.ToUpper(entries[i]) < strings.ToUpper(entries[j]) })
	block := make([]uint16, 0, len(entries)*64+1)
	for _, entry := range entries {
		if strings.IndexByte(entry, 0) >= 0 {
			return nil, errors.New("environment entry contains NUL")
		}
		encoded, err := windows.UTF16FromString(entry)
		if err != nil {
			return nil, err
		}
		block = append(block, encoded...)
	}
	block = append(block, 0)
	if len(entries) == 0 {
		block = append(block, 0)
	}
	return block, nil
}

func makePipe(childReads bool) (windows.Handle, windows.Handle, error) {
	sa := windows.SecurityAttributes{Length: uint32(unsafe.Sizeof(windows.SecurityAttributes{})), InheritHandle: 1}
	var r, w windows.Handle
	if err := windows.CreatePipe(&r, &w, &sa, 0); err != nil {
		return 0, 0, err
	}
	parentHandle := r
	if childReads {
		parentHandle = w
	}
	if err := windows.SetHandleInformation(parentHandle, windows.HANDLE_FLAG_INHERIT, 0); err != nil {
		closeHandles(r, w)
		return 0, 0, err
	}
	return r, w, nil
}

func createJob() (windows.Handle, error) {
	job, err := windows.CreateJobObject(nil, nil)
	if err != nil {
		return 0, err
	}
	var limits windows.JOBOBJECT_EXTENDED_LIMIT_INFORMATION
	limits.BasicLimitInformation.LimitFlags = windows.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
	if _, err := windows.SetInformationJobObject(job, windows.JobObjectExtendedLimitInformation, uintptr(unsafe.Pointer(&limits)), uint32(unsafe.Sizeof(limits))); err != nil {
		_ = windows.CloseHandle(job)
		return 0, err
	}
	return job, nil
}

func (p *windowsJobProcess) ActiveCount() (uint32, error) {
	p.opMu.RLock()
	defer p.opMu.RUnlock()
	return p.activeCount()
}

func (p *windowsJobProcess) activeCount() (uint32, error) {
	var info accounting
	err := windows.QueryInformationJobObject(p.job, windows.JobObjectBasicAccountingInformation, uintptr(unsafe.Pointer(&info)), uint32(unsafe.Sizeof(info)), nil)
	return info.ActiveProcesses, err
}
func (p *windowsJobProcess) PID() int { return p.pid }

func (p *windowsJobProcess) Signal(signal os.Signal) error {
	return fmt.Errorf("Windows child signal %v is unsupported; stop uses bounded Job termination", signal)
}

func (p *windowsJobProcess) Kill() error {
	p.opMu.RLock()
	defer p.opMu.RUnlock()
	if p.closed || p.process == 0 {
		return os.ErrProcessDone
	}
	if p.unassigned {
		return windows.TerminateProcess(p.process, 130)
	}
	return windows.TerminateJobObject(p.job, 130)
}

func (p *windowsJobProcess) duplicateProcessForWait() (windows.Handle, error) {
	p.opMu.RLock()
	defer p.opMu.RUnlock()
	if p.closed || p.process == 0 {
		return 0, os.ErrProcessDone
	}
	var duplicate windows.Handle
	current := windows.CurrentProcess()
	if err := windows.DuplicateHandle(current, p.process, current, &duplicate, windows.SYNCHRONIZE|windows.PROCESS_QUERY_LIMITED_INFORMATION, false, 0); err != nil {
		return 0, fmt.Errorf("duplicate process wait handle: %w", err)
	}
	return duplicate, nil
}

func (p *windowsJobProcess) Wait() error {
	process, err := p.duplicateProcessForWait()
	if err != nil {
		return err
	}
	defer windows.CloseHandle(process)
	state, err := windows.WaitForSingleObject(process, 0xffffffff)
	if err != nil {
		return err
	}
	if state != uint32(windows.WAIT_OBJECT_0) {
		return fmt.Errorf("direct process wait returned %d", state)
	}
	var code uint32
	if err := windows.GetExitCodeProcess(process, &code); err != nil {
		return err
	}
	if code != 0 {
		return fmt.Errorf("stdio child exited with code %d", code)
	}
	return nil
}

func (p *windowsJobProcess) WaitDirect(timeout time.Duration) (uint32, error) {
	process, err := p.duplicateProcessForWait()
	if err != nil {
		return 0, err
	}
	defer windows.CloseHandle(process)
	if err := waitDirect(process, timeout); err != nil {
		return 0, err
	}
	var code uint32
	if err := windows.GetExitCodeProcess(process, &code); err != nil {
		return 0, err
	}
	return code, nil
}

func (p *windowsJobProcess) CancelAndWait(timeout time.Duration) error {
	p.opMu.Lock()
	defer p.opMu.Unlock()
	return p.cancelAndWait(timeout)
}

func (p *windowsJobProcess) cancelAndWait(timeout time.Duration) error {
	deadline := time.Now().Add(timeout)
	if p.unassigned {
		killErr := windows.TerminateProcess(p.process, 130)
		if err := waitDirectUntil(p.process, deadline); err != nil {
			return errors.Join(fmt.Errorf("unassigned child cleanup unverified: %w", err), killErr)
		}
		p.unassigned = false
		return nil
	}
	active, err := p.activeCount()
	if err != nil {
		return fmt.Errorf("query Job before cancellation: %w", err)
	}
	if active > 0 {
		if err := windows.TerminateJobObject(p.job, 130); err != nil {
			return fmt.Errorf("terminate Job: %w", err)
		}
	}
	if err := waitForEmptyUntil(p.job, deadline); err != nil {
		return err
	}
	if err := waitDirectUntil(p.process, deadline); err != nil {
		return err
	}
	return nil
}

func (p *windowsJobProcess) Close() error {
	p.opMu.Lock()
	defer p.opMu.Unlock()
	if p.closed {
		return p.closeErr
	}
	if err := p.cancelAndWait(5 * time.Second); err != nil {
		// Keep pipes and handles available for an explicit retry. Closing pipes
		// before Job emptiness is verified can block behind a descendant.
		return fmt.Errorf("close with unverified Job cleanup: %w", err)
	}
	for _, f := range []*os.File{p.Stdin, p.Stdout, p.Stderr} {
		if f != nil {
			if err := f.Close(); err != nil && !errors.Is(err, os.ErrClosed) {
				p.closeErr = errors.Join(p.closeErr, err)
			}
		}
	}
	p.closeErr = errors.Join(p.closeErr, closeHandlesChecked(p.thread, p.process, p.job))
	p.thread, p.process, p.job = 0, 0, 0
	p.closed = true
	return p.closeErr
}

func waitForEmpty(job windows.Handle, timeout time.Duration) error {
	return waitForEmptyUntil(job, time.Now().Add(timeout))
}

func waitDirect(process windows.Handle, timeout time.Duration) error {
	return waitDirectUntil(process, time.Now().Add(timeout))
}
func waitForEmptyUntil(job windows.Handle, deadline time.Time) error {
	for {
		var info accounting
		if err := windows.QueryInformationJobObject(job, windows.JobObjectBasicAccountingInformation, uintptr(unsafe.Pointer(&info)), uint32(unsafe.Sizeof(info)), nil); err != nil {
			return fmt.Errorf("query Job active count: %w", err)
		}
		if info.ActiveProcesses == 0 {
			return nil
		}
		remaining := time.Until(deadline)
		if remaining <= 0 {
			return fmt.Errorf("Job cleanup unverified: active processes=%d", info.ActiveProcesses)
		}
		time.Sleep(min(10*time.Millisecond, remaining))
	}
}

func waitDirectUntil(process windows.Handle, deadline time.Time) error {
	remaining := time.Until(deadline)
	if remaining <= 0 {
		return errors.New("direct process cleanup deadline expired")
	}
	state, err := windows.WaitForSingleObject(process, uint32(remaining/time.Millisecond))
	if err != nil {
		return err
	}
	if state != uint32(windows.WAIT_OBJECT_0) {
		return fmt.Errorf("direct process not signaled: wait=%d", state)
	}
	return nil
}

func closeHandles(handles ...windows.Handle) {
	for _, h := range handles {
		if h != 0 {
			_ = windows.CloseHandle(h)
		}
	}
}
func duplicateStderrHandle(writer io.Writer) (windows.Handle, error) {
	var source *os.File
	if file, ok := writer.(*os.File); ok && file != nil {
		source = file
	} else if writer == nil {
		file, err := os.OpenFile(os.DevNull, os.O_WRONLY, 0)
		if err != nil {
			return 0, err
		}
		defer file.Close()
		source = file
	} else {
		return 0, errors.New("Windows Job owner requires stderr to be an *os.File or nil")
	}
	var duplicate windows.Handle
	if err := windows.DuplicateHandle(windows.CurrentProcess(), windows.Handle(source.Fd()), windows.CurrentProcess(), &duplicate, 0, true, windows.DUPLICATE_SAME_ACCESS); err != nil {
		return 0, fmt.Errorf("duplicate child stderr handle: %w", err)
	}
	return duplicate, nil
}

func capturedStderrFile(handle windows.Handle, capture bool) *os.File {
	if !capture || handle == 0 {
		return nil
	}
	return os.NewFile(uintptr(handle), "owner-test-stderr")
}

func closeHandlesChecked(handles ...windows.Handle) error {
	var errs []error
	for _, handle := range handles {
		if handle != 0 {
			if err := windows.CloseHandle(handle); err != nil {
				errs = append(errs, err)
			}
		}
	}
	return errors.Join(errs...)
}
