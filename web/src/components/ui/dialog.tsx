/*
 * shadcn-style dialog over Radix: focus is trapped, Escape closes, and focus
 * returns to what opened it.
 *
 *   <Dialog open={open} onOpenChange={setOpen}>
 *     <DialogContent title="Start a run" description="…">…</DialogContent>
 *   </Dialog>
 */
import { X } from "lucide-react";
import { Dialog as Primitive } from "radix-ui";
import { useRef, type ComponentProps, type ReactNode } from "react";
import { cn } from "@/lib/cn";

export const Dialog = Primitive.Root;
export const DialogTrigger = Primitive.Trigger;
export const DialogClose = Primitive.Close;

export function DialogContent({
  title,
  description,
  className,
  children,
  onOpenAutoFocus,
  onCloseAutoFocus,
  ...props
}: Omit<ComponentProps<typeof Primitive.Content>, "title"> & {
  title: ReactNode;
  description?: ReactNode;
}) {
  // Radix gives focus back to a DialogTrigger only. A dialog opened by state has
  // none, so remember what had focus when it opened.
  const opener = useRef<HTMLElement | null>(null);
  return (
    <Primitive.Portal>
      <Primitive.Overlay className="fixed inset-0 z-40 bg-black/55" />
      <Primitive.Content
        className={cn(
          "fixed top-1/2 left-1/2 z-50 grid max-h-[calc(100dvh-2rem)] w-[calc(100vw-2rem)] max-w-md",
          "-translate-x-1/2 -translate-y-1/2 gap-3 overflow-auto rounded-xl border border-line",
          "bg-panel p-4 shadow-2xl",
          className,
        )}
        {...(description ? {} : { "aria-describedby": undefined })}
        onOpenAutoFocus={(event) => {
          opener.current = document.activeElement as HTMLElement | null;
          onOpenAutoFocus?.(event);
        }}
        onCloseAutoFocus={(event) => {
          onCloseAutoFocus?.(event);
          if (event.defaultPrevented || !opener.current?.isConnected) return;
          event.preventDefault();
          opener.current.focus();
        }}
        {...props}
      >
        <div className="flex items-start gap-3">
          <Primitive.Title className="flex-1 text-sm font-semibold">{title}</Primitive.Title>
          <Primitive.Close aria-label="Close" className="rounded p-0.5 text-muted hover:text-ink">
            <X aria-hidden className="size-4" />
          </Primitive.Close>
        </div>
        {description && (
          <Primitive.Description className="text-muted">{description}</Primitive.Description>
        )}
        {children}
      </Primitive.Content>
    </Primitive.Portal>
  );
}
