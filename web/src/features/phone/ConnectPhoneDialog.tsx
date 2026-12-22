import { NotBuilt } from "@/components/not-built";
import { Dialog, DialogContent } from "@/components/ui/dialog";

/** Opened from the top bar of the computer layout. */
export default function ConnectPhoneDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent title="Connect a phone">
        <NotBuilt task="T26">A QR code with a one-time link that signs a phone in.</NotBuilt>
      </DialogContent>
    </Dialog>
  );
}
