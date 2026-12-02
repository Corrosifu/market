import { useId, useLayoutEffect, useRef, type ReactNode } from "react";

export function Dialog({ title, children, onDismiss }: {
  title: string;
  children: ReactNode;
  onDismiss: () => void;
}) {
  const id = useId();
  const ref = useRef<HTMLDialogElement>(null);

  useLayoutEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    dialog.querySelector<HTMLElement>("[data-initial-focus]")?.focus();
    return () => dialog.close();
  }, []);

  return <dialog ref={ref} className="internal-dialog" aria-labelledby={id}
    onCancel={(event) => {
      event.preventDefault();
      onDismiss();
    }}
    onKeyDown={(event) => {
      if (event.key !== "Tab") return;
      const controls = Array.from(event.currentTarget.querySelectorAll<HTMLElement>(
        "button:enabled, input:enabled, select:enabled, textarea:enabled, a[href]",
      ));
      const edge = event.shiftKey ? controls.at(0) : controls.at(-1);
      if (!edge || edge === document.activeElement || !controls.includes(document.activeElement as HTMLElement)) {
        event.preventDefault();
        (event.shiftKey ? controls.at(-1) : controls.at(0))?.focus();
      }
    }}>
    <div className="stack">
      <h3 id={id}>{title}</h3>
      {children}
    </div>
  </dialog>;
}
