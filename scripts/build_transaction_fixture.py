"""Real build transaction and shutdown barriers in private namespace."""
import select, subprocess, threading
from unittest.mock import patch
import build_executor_fixture as fixture
import isolated_build


def cases(e,g,t,raw,base,budget):
    run=subprocess.run
    prepared=[]
    def verify(path):
        assert budget.used==e.limit
        prepared.append(path.read_bytes())
        return prepared[-1]
    def fail(args,*a,**kw):
        if args[0]=='umount' and str(args[-1]).startswith(str(base/'build-')) and not str(args[-1]).endswith('-mount'):
            raise subprocess.CalledProcessError(1,args)
        return run(args,*a,**kw)
    with patch.object(subprocess,'run',fail):
        try:e.execute(g,verify_output=verify)
        except subprocess.CalledProcessError:pass
        else:raise AssertionError('result escaped failed cleanup')
        assert prepared==[b'ok'] and budget.used==e.limit
    e.reap(); assert budget.used==0
    g=e.inputs.install(t.roots,raw,origins=t.origins)
    assert e.execute(g,verify_output=verify)==b'ok' and budget.used==0
    print('prepared result withheld on cleanup failure PASS',flush=True)
    real=subprocess.Popen; original=isolated_build.command
    active=threading.Event(); closed=threading.Event(); errors=[]; procs=[]
    def launch(args,*a,**kw):
        proc=real(args,*a,**kw)
        if args[0]=='/usr/bin/bwrap':
            procs.append(proc)
            assert select.select([proc.stdout],[],[],3)[0]
            assert proc.stdout.readline()==b'ACTIVE\n'
            active.set()
        return proc
    def close():
        try:
            assert active.wait(3)
            e.close()
        except BaseException as exc:errors.append(exc)
        finally:closed.set()
    worker=threading.Thread(target=close); worker.start()
    try:
        with patch.object(subprocess,'Popen',launch),patch.object(isolated_build,'command',lambda *a,**kw:original(*a,**kw)+['fault-pause']):
            try:e.execute(g,verify_output=lambda _: (_ for _ in ()).throw(AssertionError('cancelled output')))
            except RuntimeError as exc:assert 'cancelled' in str(exc)
            else:raise AssertionError('shutdown accepted result')
    finally:worker.join(3)
    assert closed.is_set() and not errors,errors
    assert len(procs)==1 and procs[0].returncode is not None
    assert budget.used==t.b.used==0 and not list(base.glob('build-*'))
    try:e.execute(g)
    except ValueError as exc:assert 'closing' in str(exc)
    else:raise AssertionError('shutdown admission accepted')
    print('active shutdown cancellation and admission rejection PASS',flush=True)

def boundary_cases(e,g,t,raw,base,budget):
    # Retain a real workspace through an injected unmount failure, including close.
    run=subprocess.run
    def fail(args,*a,**kw):
        if args[0]=='umount' and str(args[-1]).startswith(str(base/'build-')) and not str(args[-1]).endswith('-mount'):
            raise subprocess.CalledProcessError(1,args)
        return run(args,*a,**kw)
    # Separate executor instances share the trusted launcher, not shutdown state.
    from build_input_admission import BuildInputs
    from isolated_build import BuildExecutor
    import hashlib
    def fresh():
        a=BuildInputs(hashlib.sha256(raw).hexdigest(),t.b,{k:8*1048576 for k in t.roots},origin_pins=t.m['origins'])
        gen=a.install(t.roots,raw,origins=t.origins)
        return BuildExecutor(a,base,budget,e.limit,launcher_fd=e._fd,launcher_digest=e._digest),gen
    x,h=fresh()
    try:
        with patch.object(subprocess,'run',fail):
            for action in (lambda:x.execute(h),x.close,x.close):
                try:action()
                except subprocess.CalledProcessError:pass
                else:raise AssertionError('cleanup failure suppressed')
                assert budget.used==x.limit and len(x._pending)==1
        x.close();x.close()
        assert budget.used==0 and not x._pending
        print('shutdown while cleanup pending and repeated shutdown PASS',flush=True)
    finally:x.close()
    x,h=fresh()
    entered=threading.Event(); release=threading.Event(); errors=[]; rejected=[]
    def verify(path):
        entered.set();assert release.wait(3)
        return path.read_bytes()
    def shutdown():
        try:
            assert entered.wait(3)
            x.close()
        except BaseException as exc:errors.append(exc)
    def admission():
        try:
            assert x._shutdown.wait(3)
            try:x.execute(h)
            except ValueError as exc:assert 'closing' in str(exc);rejected.append(True)
            else:raise AssertionError('admitted during shutdown')
        except BaseException as exc:errors.append(exc)
        finally:release.set()
    workers=[threading.Thread(target=f) for f in (shutdown,admission)]
    for w in workers:w.start()
    try:
        try:x.execute(h,verify_output=verify)
        except RuntimeError as exc:assert 'cancelled' in str(exc)
        else:raise AssertionError('verified result escaped shutdown')
    finally:
        release.set()
        for w in workers:w.join(3)
        x.close()
    assert not errors and rejected==[True] and all(not w.is_alive() for w in workers),errors
    assert budget.used==0 and not list(base.glob('build-*'))
    print('shutdown while verification and concurrent admission rejection PASS',flush=True)
    cases(e,g,t,raw,base,budget)

if __name__=='__main__':
    fixture.fault_cases=boundary_cases
    fixture.main()
