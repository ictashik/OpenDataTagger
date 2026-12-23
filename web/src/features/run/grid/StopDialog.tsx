import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";

export function StopDialog({
  open,
  onOpenChange,
  onStop,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onStop: () => void;
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        title="Stop this run?"
        description="Cells that are not answered yet are cancelled. Answers already received are kept."
      >
        <div className="flex justify-end gap-2">
          <Button onClick={() => onOpenChange(false)}>Keep running</Button>
          <Button
            variant="danger"
            onClick={() => {
              onOpenChange(false);
              onStop();
            }}
          >
            Stop run
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
