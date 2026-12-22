import type { ReactNode } from "react";

/** The frame of an ordinary screen: one heading, its actions, the content. */
export function Page({
  title,
  actions,
  children,
}: {
  title: string;
  actions?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <div className="grid content-start gap-3 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <h1 className="mr-auto font-sans text-lg font-semibold">{title}</h1>
        {actions}
      </div>
      {children}
    </div>
  );
}
