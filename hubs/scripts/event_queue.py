#!/usr/bin/env python3
"""수신 이벤트 단일 소비 큐. 수신 콜백은 ack 뒤 put 만 하고, 소비 스레드 하나가 도착 순서대로 처리함.

처리가 느려도 ack 가 밀리지 않고(Slack 3초 제한), 연달아 온 이벤트가 겹쳐 실행되지 않음.
소비 중 예외는 on_error 로 넘기고 다음 이벤트로 계속함.
"""
import queue
import threading
from typing import Any, Callable

JOIN_S = 5.0  # close 가 소비 스레드를 기다리는 상한. 처리 중인 이벤트가 멈춰 있어도 종료를 막지 않음
_STOP = object()


class EventQueue:
    def __init__(self, handle: Callable[[Any], None], on_error: Callable[[Exception], None]) -> None:
        self._handle, self._on_error = handle, on_error
        self._q: queue.Queue = queue.Queue()
        self._closed = False
        self._lock = threading.Lock()  # put 과 close 의 경합 방지: 닫힌 뒤 put 이 센티널 뒤에 쌓이지 않게
        self._thread = threading.Thread(target=self._run, name="event-queue", daemon=True)
        self._thread.start()

    def put(self, item: Any) -> bool:
        """큐에 넣고 바로 반환. 닫힌 큐면 False"""
        with self._lock:
            if self._closed:
                return False
            self._q.put(item)
            return True

    def close(self, timeout_s: float = JOIN_S) -> None:
        """남은 이벤트를 처리한 뒤 소비 스레드 종료. timeout_s 안에 못 끝나면 데몬 스레드로 두고 반환"""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._q.put(_STOP)
        self._thread.join(timeout_s)

    def _run(self) -> None:
        while True:
            item = self._q.get()
            if item is _STOP:
                return
            try:
                self._handle(item)
            except Exception as err:  # 한 이벤트 실패가 소비를 멈추지 않게 함
                try:
                    self._on_error(err)
                except Exception:  # 로깅 실패도 소비를 멈추지 않음
                    pass
