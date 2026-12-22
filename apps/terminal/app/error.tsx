"use client";

export default function Error({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  return (
    <div className="h-screen flex flex-col items-center justify-center gap-3 text-[12px]">
      <div className="text-down">Ошибка интерфейса: {error.message}</div>
      <button className="btn bg-panel2 border border-line" onClick={() => { localStorage.removeItem("swarm.view.v1"); reset(); window.location.reload(); }}>
        Вернуться в терминал
      </button>
    </div>
  );
}
