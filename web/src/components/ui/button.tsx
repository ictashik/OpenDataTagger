import { cva, type VariantProps } from "class-variance-authority";
import { Slot } from "radix-ui";
import type { ComponentProps } from "react";
import { cn } from "@/lib/cn";
import { Kbd } from "./kbd";

const button = cva(
  "inline-flex items-center justify-center gap-1.5 whitespace-nowrap rounded-md border " +
    "disabled:pointer-events-none disabled:opacity-50",
  {
    variants: {
      variant: {
        default: "border-line bg-panel text-ink hover:border-muted",
        primary: "border-accent bg-accent font-semibold text-on-accent hover:opacity-90",
        ghost: "border-transparent text-muted hover:bg-panel hover:text-ink",
        danger: "border-failed bg-panel text-failed hover:bg-failed-soft",
      },
      size: {
        sm: "px-2 py-0.5 text-[11px]",
        md: "px-2.5 py-1 text-xs",
        /** Full width, for the phone. */
        lg: "w-full rounded-[10px] px-4 py-2.5 font-sans text-sm font-semibold",
      },
    },
    defaultVariants: { variant: "default", size: "md" },
  },
);

export type ButtonProps = ComponentProps<"button"> &
  VariantProps<typeof button> & {
    /** Style the child (a link, say) as a button. */
    asChild?: boolean;
    /** Key hint shown inside the button. */
    kbd?: string;
  };

export function Button({
  className,
  variant,
  size,
  asChild,
  kbd,
  type = "button",
  children,
  ...props
}: ButtonProps) {
  const classes = cn(button({ variant, size }), className);
  if (asChild) {
    return (
      <Slot.Root className={classes} {...props}>
        {children}
      </Slot.Root>
    );
  }
  return (
    <button type={type} className={classes} {...props}>
      {children}
      {kbd && <Kbd>{kbd}</Kbd>}
    </button>
  );
}
