"""Serialized lifecycle operations. HTTP unresponsiveness never kills a show."""
from __future__ import annotations

from collections import deque
import logging
import os
from pathlib import Path
import secrets
import subprocess
import threading
import time
import uuid

from .config import port_available, preflight, service_ports
from .protocol import AppClient, ProtocolError, atomic_json, read_json
from . import windows

LOG = logging.getLogger('bandaoke.supervisor')


class LifecycleError(RuntimeError):
    pass


class Manager:
    def __init__(self, config, control_url='', control_token='', *,
                 launch=windows.launch_owned, adopt=windows.adopt_owned,
                 validate=preflight, app_client_factory=AppClient):
        self.config, self.control_url, self.control_token = config, control_url, control_token
        self.launch, self.adopt, self.validate = launch, adopt, validate
        self.app_client_factory = app_client_factory
        self.server = self.browser = self.app = None
        self.instance = self.server_token = None
        self._operation_lock = threading.Lock()
        self._state_lock = threading.RLock()
        self._worker = None
        self._last_probe = 0.0
        self._last_owned_exit = 0.0
        self._health_failures = 0
        self._crashes = deque()
        self._next_retry = None
        self._ownership_uncertain = False
        self._desired_running = False
        self._status = {
            'state': 'stopped', 'server_ready': False, 'browser_running': False,
            'server_pid': None, 'instance': None, 'warning': '', 'operation': None,
            'error': '', 'message': 'Bandaoke is stopped.', 'root_id': config.root_id,
            'app_port': config.server_port, 'version': '1.2.0-settings-lifecycle-rc1',
            'crash_restarts': 0, 'log_directory': str(config.state_dir / 'logs'),
        }
        config.state_dir.mkdir(parents=True, exist_ok=True)
        (config.state_dir / 'logs').mkdir(exist_ok=True)
        if os.name != 'nt':
            os.chmod(config.state_dir, 0o700)

    def status(self):
        with self._state_lock:
            return dict(self._status)

    def _set(self, state=None, **values):
        with self._state_lock:
            if state is not None:
                previous = self._status['state']
                self._status['state'] = state
                if previous != state:
                    LOG.info('Lifecycle %s -> %s', previous, state)
            self._status.update(values)

    def _record(self, process):
        if process is None:
            return None
        return {'pid': process.pid, 'creation_time': process.creation_time, 'job_name': process.job_name}

    def _persist(self, pending=None):
        atomic_json(self.config.state_dir / 'ownership.json', {
            'schema_version': 1, 'root_id': self.config.root_id,
            'server': self._record(self.server), 'browser': self._record(self.browser),
            'instance': self.instance, 'server_token': self.server_token,
            'pending': pending,
            'desired_running': self._desired_running,
        })

    def _save_crashes(self):
        atomic_json(self.config.state_dir / 'recovery.json', {'attempts': list(self._crashes)})

    def _authorize(self, action, acknowledge, force):
        if action not in ('start', 'stop', 'restart', 'open_browser', 'force_stop'):
            raise LifecycleError('Unknown supervisor action.')
        if self._ownership_uncertain:
            raise LifecycleError('Process ownership is unresolved. No process was closed or started. Check the recovery notes and logs.')
        if action == 'force_stop' and force is not True:
            raise LifecycleError('Force stop requires explicit confirmation in the recovery controller.')
        if action in ('stop', 'restart') and self.server and self.server.poll() is None:
            try:
                health = self.app.health()
            except Exception as exc:
                raise LifecycleError('The server cannot confirm its state. Check the show, then use the recovery controller if a forced stop is needed.') from exc
            warning = str(health.get('warning') or '')
            self._set(warning=warning)
            if warning and acknowledge != warning:
                raise LifecycleError(warning + ' Confirm the current warning before stopping.')

    def request(self, action, acknowledge='', force=False):
        if not self._operation_lock.acquire(blocking=False):
            raise LifecycleError('A lifecycle operation is already in progress.')
        try:
            self._authorize(action, acknowledge, force)
            operation = uuid.uuid4().hex
            self._set(operation=operation, error='')
            self._worker = threading.Thread(target=self._background, args=(action,),
                                            daemon=True, name='bandaoke-lifecycle')
            self._worker.start()
            return {'accepted': True, 'operation': operation}
        except BaseException:
            self._operation_lock.release()
            raise

    def _background(self, action):
        try:
            self._execute(action)
        except Exception as exc:
            LOG.exception('Lifecycle operation failed: %s', action)
            self._set('failed', error=str(exc), message='Operation stopped. Check the recovery controller.')
        finally:
            self._set(operation=None)
            self._operation_lock.release()

    def perform(self, action, acknowledge='', force=False):
        """Synchronous operation for CLI/tests; shares the same serialization gate."""
        if not self._operation_lock.acquire(blocking=False):
            raise LifecycleError('A lifecycle operation is already in progress.')
        try:
            self._authorize(action, acknowledge, force)
            self._set(operation=uuid.uuid4().hex, error='')
            self._execute(action)
            return self.status()
        except Exception as exc:
            self._set('failed', error=str(exc))
            raise
        finally:
            self._set(operation=None)
            self._operation_lock.release()

    def _execute(self, action):
        self._next_retry = None
        if action == 'open_browser':
            if not self.server or self.server.poll() is not None or not self.app.health().get('ready'):
                raise LifecycleError('Start Bandaoke and wait for server readiness before opening its workspace.')
            self._open_browser()
        elif action == 'start':
            if self.server and self.server.poll() is None:
                if not self.app.health().get('ready'):
                    raise LifecycleError('The existing server is not ready; another server was not started.')
                self._desired_running = True
                self._persist()
                self._open_browser()
            else:
                self._crashes.clear()
                self._save_crashes()
                self._set(crash_restarts=0)
                self._start()
        elif action in ('stop', 'force_stop', 'restart'):
            self._stop(force=action == 'force_stop')
            if action == 'restart':
                self._crashes.clear()
                self._save_crashes()
                self._set(crash_restarts=0)
                self._start()

    def _wait_tree(self, process, timeout):
        deadline = time.monotonic() + timeout
        while process.tree_alive():
            if time.monotonic() >= deadline:
                return False
            time.sleep(.05)
        return True

    def _release_dead_server(self):
        if not self.server:
            return
        if self.server.poll() is None:
            raise LifecycleError('The previous owned server is still running.')
        if self.server.tree_alive():
            self.server.terminate_tree()
            if not self._wait_tree(self.server, 5):
                raise LifecycleError('Owned server children have not exited; replacement was cancelled.')
        self.server.close()
        self._last_owned_exit = time.monotonic()
        self.server = self.app = None
        self.instance = self.server_token = None
        self._persist()

    def _log_path(self, role):
        folder = self.config.state_dir / 'logs'
        # Rotate between launches, never truncate a live child log.
        paths = sorted(folder.glob(role + '-*.log'), key=lambda p: p.stat().st_mtime)
        for path in paths[:-4]:
            try:
                path.unlink()
            except OSError:
                pass
        return folder / (role + '-' + time.strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:8] + '.log')

    def _start(self):
        # A manual Start can race the monitor after a crash. Never carry the
        # previous workspace/hidden playback engine into a replacement server.
        self._close_browser()
        self._release_dead_server()
        if os.name == 'nt' and time.monotonic() - self._last_owned_exit < 60:
            deadline = time.monotonic() + min(self.config.startup_timeout, 30)
            ports = service_ports(self.config)
            while any(not port_available(port) for port in ports) and time.monotonic() < deadline:
                self._set(message='Previous server exited; waiting for Windows to release the listener port.')
                time.sleep(.25)
        # Even test-injected validation cannot bypass the main listener check.
        if not port_available(self.config.server_port):
            raise LifecycleError('Bandaoke port is occupied by an unowned process; it was left untouched.')
        self.validate(self.config)
        self._desired_running = True
        self._set('starting', server_ready=False, error='', message='Starting one Bandaoke server; waiting for authenticated readiness.')
        self.instance, self.server_token = uuid.uuid4().hex, secrets.token_urlsafe(48)
        name = 'Local\\BandaokeSupervisor-server-' + uuid.uuid4().hex
        self._persist(pending={'role': 'server', 'job_name': name})
        env = os.environ.copy()
        env.update(self.config.environment)
        env.update({'BANDAOKE_SUPERVISED': '1',
                    'BANDAOKE_SUPERVISOR_INSTANCE': self.instance,
                    'BANDAOKE_SUPERVISOR_SERVER_TOKEN': self.server_token,
                    'BANDAOKE_SUPERVISOR_CONTROL_URL': self.control_url,
                    'BANDAOKE_SUPERVISOR_CONTROL_TOKEN': self.control_token,
                    'PORT': str(self.config.server_port)})
        if self.config.data_dir is not None:
            env['BANDAOKE_DATA_DIR'] = str(self.config.data_dir)
        try:
            self.server = self.launch(self.config.command, cwd=self.config.app_root, env=env,
                                      log_path=self._log_path('server'), role='server', job_name=name)
            self.app = self.app_client_factory(self.config, self.instance, self.server_token, self.server.pid)
            self._persist()
            self._set(server_pid=self.server.pid, instance=self.instance)
            deadline = time.monotonic() + self.config.startup_timeout
            last_error = 'Server has not responded yet.'
            while time.monotonic() < deadline:
                if self.server.poll() is not None:
                    raise LifecycleError('The new server exited before readiness. See its server log.')
                try:
                    health = self.app.health()
                    if health.get('ready') is True:
                        self._set('running', server_ready=True, warning=str(health.get('warning') or ''),
                                  message='Bandaoke server is ready. Audio and mixer readiness must be checked in Bandaoke.')
                        break
                except ProtocolError as exc:
                    last_error = str(exc)
                time.sleep(.1)
            else:
                raise LifecycleError('Startup readiness timed out. ' + last_error)
        except BaseException:
            # This is only the newly-created, owned tree; no existing show is killed.
            if self.server:
                self.server.terminate_tree()
                if not self._wait_tree(self.server, 5):
                    self._set(server_ready=False, message='New server cleanup is incomplete; recovery is required.')
                    self._persist()
                    raise
                self.server.close()
                self.server = self.app = None
            self.instance = self.server_token = None
            self._set(server_ready=False, server_pid=None, instance=None)
            self._persist()
            raise
        self._health_failures = 0
        self._last_probe = time.monotonic()
        # Browser failure leaves a healthy server available for diagnosis/retry.
        self._open_browser()

    def _open_browser(self):
        if not self.config.browser_enabled:
            self._set(browser_running=False)
            return
        if self.browser:
            if self.browser.tree_alive():
                self._set(browser_running=True, message='The managed Bandaoke workspace is already open.')
                return
            self.browser.close()
            self.browser = None
        executable = windows.locate_browser(self.config.browser_executable)
        self.config.browser_profile.mkdir(parents=True, exist_ok=True)
        name = 'Local\\BandaokeSupervisor-browser-' + uuid.uuid4().hex
        self._persist(pending={'role': 'browser', 'job_name': name})
        args = [str(executable), '--user-data-dir=' + str(self.config.browser_profile),
                '--no-first-run', '--no-default-browser-check', '--disable-background-mode',
                '--disable-session-crashed-bubble',
                '--app=http://localhost:' + str(self.config.server_port) + '/workspace#mc']
        try:
            self.browser = self.launch(args, cwd=self.config.app_root, log_path=self._log_path('browser'),
                                       role='browser', job_name=name)
            self._persist()
            # Chromium may hand off to another process using the same profile.
            time.sleep(.5)
            if self.browser.poll() is not None or not self.browser.tree_alive():
                if self.browser.tree_alive():
                    self.browser.terminate_tree()
                    if not self._wait_tree(self.browser, 5):
                        raise LifecycleError('Browser ownership could not be confirmed; recovery is required.')
                self.browser.close()
                self.browser = None
                self._persist()
                raise LifecycleError('Managed browser did not stay running. An existing process may be using its profile; no other browser was closed.')
            self._set(browser_running=True)
        except BaseException:
            self._persist()
            raise

    def _close_browser(self):
        if not self.browser:
            self._set(browser_running=False)
            return
        if self.browser.tree_alive() and not self.browser.browser_close(self.config.browser_close_timeout):
            self.browser.terminate_tree()
            if not self._wait_tree(self.browser, 5):
                raise LifecycleError('The owned browser has not closed; restart was cancelled.')
        self.browser.close()
        self.browser = None
        self._set(browser_running=False)
        self._persist()

    def _stop(self, force=False):
        self._desired_running = False
        self._persist()
        self._set('stopping', server_ready=False, message='Closing the managed workspace and waiting for the owned server to exit.')
        self._close_browser()
        if self.server and self.server.poll() is None:
            if force:
                self.server.terminate_tree()
            else:
                self.app.stop()
            try:
                self.server.wait(timeout=self.config.shutdown_timeout)
            except subprocess.TimeoutExpired as exc:
                raise LifecycleError('The server did not exit within the shutdown timeout. No replacement was started. Use the controller to inspect or explicitly force-stop its owned processes.') from exc
        self._release_dead_server()
        self._set('stopped', server_ready=False, server_pid=None, instance=None,
                  warning='', error='', message='Bandaoke is stopped. The supervisor remains available.')

    def recover(self):
        """Reattach verified Windows survivors without changing a live performance."""
        saved = read_json(self.config.state_dir / 'ownership.json')
        crashes = read_json(self.config.state_dir / 'recovery.json')
        if isinstance(crashes, dict):
            self._crashes = deque(x for x in crashes.get('attempts', []) if type(x) in (int, float) and 0 <= time.time() - x < self.config.crash_window_seconds)
        if not saved:
            return
        try:
            if saved.get('root_id') != self.config.root_id or saved.get('schema_version') != 1:
                raise LifecycleError('Saved ownership belongs to a different installation.')
            self._desired_running = saved.get('desired_running', True) is True
            if saved.get('pending') and not windows.job_absent(saved['pending'].get('job_name')):
                raise LifecycleError('A previous supervisor stopped during process creation. Ownership requires review; automatic launch is disabled.')
            for role in ('server', 'browser'):
                item = saved.get(role)
                if item:
                    try:
                        obj = self.adopt(item['job_name'], item['pid'], item['creation_time'])
                        setattr(self, role, obj)
                    except windows.OwnershipGone:
                        # An OS-proven missing Job is normal after Windows reboot.
                        # Never treat access denied or an unknown PID as absence.
                        continue
            if self.server:
                self.instance, self.server_token = saved['instance'], saved['server_token']
                self.app = self.app_client_factory(self.config, self.instance, self.server_token, self.server.pid)
                try:
                    health = self.app.health()
                    self._set('running' if health.get('ready') else 'degraded',
                              server_ready=health.get('ready') is True, server_pid=self.server.pid,
                              instance=self.instance, warning=str(health.get('warning') or ''),
                              browser_running=bool(self.browser and self.browser.tree_alive()),
                              message='Reconnected to the verified running Bandaoke session.')
                except ProtocolError:
                    # The Job and process identity are still proven. Keep native
                    # recovery available even if the application endpoint hangs.
                    self._set('degraded', server_ready=False, server_pid=self.server.pid,
                              instance=self.instance,
                              browser_running=bool(self.browser and self.browser.tree_alive()),
                              error='Reattached the owned process, but application health is unavailable. Check the show before recovery.')
            elif self.browser:
                raise LifecycleError('A managed browser survived without its server. Recovery is required.')
            else:
                self._desired_running = False
            self._persist()
        except Exception as exc:
            self._ownership_uncertain = True
            self._set('recovery_needed', error=str(exc), server_ready=False,
                      message='Existing processes were left untouched. Automatic startup is disabled.')

    def tick(self):
        if not self._operation_lock.acquire(blocking=False):
            return
        try:
            if self._ownership_uncertain:
                return
            if self.server and self.server.poll() is not None:
                self._set('recovering', server_ready=False, message='The owned server exited. Preparing bounded recovery.')
                self._close_browser()
                self._release_dead_server()
                if self._desired_running:
                    self._schedule_recovery()
                else:
                    self._set('stopped', server_ready=False, server_pid=None, instance=None,
                              warning='', error='', message='The requested server shutdown has completed.')
            if self._next_retry is not None and time.monotonic() >= self._next_retry:
                self._next_retry = None
                try:
                    self._start()
                except Exception as exc:
                    self._set('failed', error=str(exc))
                    LOG.exception('Automatic server recovery failed')
                    if not self.server:
                        self._schedule_recovery()
                return
            if self.server and time.monotonic() - self._last_probe >= self.config.health_interval:
                self._last_probe = time.monotonic()
                try:
                    health = self.app.health()
                    if health.get('ready') is not True:
                        raise ProtocolError('Server reported that it is not ready.')
                    self._health_failures = 0
                    # A failed shutdown must remain clearly visible; do not erase it.
                    if self.status()['state'] != 'failed':
                        self._set('running', server_ready=True, warning=str(health.get('warning') or ''), error='')
                except Exception:
                    self._health_failures += 1
                    if self._health_failures >= self.config.health_failure_limit:
                        self._set('degraded', server_ready=False,
                                  error='Health checks failed. The live process has been left running.',
                                  message='Check the show; use the controller for recovery. No automatic kill was performed.')
                if self.browser and not self.browser.tree_alive():
                    self.browser.close()
                    self.browser = None
                    self._persist()
                    self._set(browser_running=False, message='Workspace closed. Use Open workspace to reopen it.')
        except Exception as exc:
            self._set('failed', error=str(exc))
            LOG.exception('Supervisor monitor failed')
        finally:
            self._operation_lock.release()

    def _schedule_recovery(self):
        now = time.time()
        while self._crashes and now - self._crashes[0] >= self.config.crash_window_seconds:
            self._crashes.popleft()
        number = len(self._crashes)
        if number >= len(self.config.crash_restart_delays):
            self._next_retry = None
            self._set('failed', error='Automatic crash recovery limit reached. Check the logs and start manually.',
                      message='Bandaoke remains stopped; repeated restarts have been prevented.',
                      crash_restarts=number, server_pid=None, instance=None)
            return
        delay = self.config.crash_restart_delays[number]
        self._crashes.append(now)
        self._save_crashes()
        self._next_retry = time.monotonic() + delay
        self._set('recovering', message='Server crash recovery ' + str(number + 1) + ' of ' + str(len(self.config.crash_restart_delays)) + ' will start in ' + str(delay) + ' seconds.',
                  crash_restarts=number + 1, server_pid=None, instance=None)

    def detach(self):
        """Exit supervisor without terminating the live show; ownership is retained."""
        if self._worker and self._worker.is_alive():
            raise LifecycleError('Wait for the lifecycle operation to finish before closing the supervisor.')
        for process in (self.browser, self.server):
            if process:
                process.close()

