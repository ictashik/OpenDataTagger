import {
  closestCenter,
  DndContext,
  KeyboardSensor,
  PointerSensor,
  useSensor,
  useSensors,
  type DragEndEvent,
} from "@dnd-kit/core";
import {
  SortableContext,
  sortableKeyboardCoordinates,
  useSortable,
  verticalListSortingStrategy,
} from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { GripVertical } from "lucide-react";
import { cn } from "@/lib/cn";
import { TYPES, type Column } from "./form";

function Item({
  column,
  selected,
  onSelect,
}: {
  column: Column;
  selected: boolean;
  onSelect: () => void;
}) {
  const { attributes, listeners, setNodeRef, setActivatorNodeRef, transform, transition, isDragging } =
    useSortable({ id: column.id });
  return (
    <li
      ref={setNodeRef}
      style={{ transform: CSS.Translate.toString(transform), transition }}
      className={cn(
        "flex items-stretch gap-1 rounded-md border bg-panel",
        selected ? "border-accent" : "border-line",
        isDragging && "relative z-10 shadow-lg",
      )}
    >
      <button
        type="button"
        ref={setActivatorNodeRef}
        {...attributes}
        {...listeners}
        aria-label={`Move ${column.name}`}
        className="cursor-grab touch-none rounded px-1 text-muted hover:text-ink"
      >
        <GripVertical aria-hidden className="size-3.5" />
      </button>
      <button
        type="button"
        onClick={onSelect}
        aria-current={selected || undefined}
        className="min-w-0 flex-1 rounded px-1 py-1.5 text-left"
      >
        <span className="block truncate font-semibold">{column.name}</span>
        <span className="block truncate text-[11px] text-muted">
          {TYPES.find((type) => type.value === column.spec.type)?.label}
          {column.spec.condition && ` · only when ${column.spec.condition.field}`}
        </span>
      </button>
    </li>
  );
}

/** The output columns in run order. Drag the handle, or use it with the keyboard. */
export function ColumnList({
  columns,
  selected,
  onSelect,
  onMove,
}: {
  columns: Column[];
  selected: string | null;
  onSelect: (id: string) => void;
  onMove: (id: string, position: number) => void;
}) {
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 4 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );
  const dragEnd = ({ active, over }: DragEndEvent) => {
    if (!over || active.id === over.id) return;
    const position = columns.findIndex((column) => column.id === over.id);
    if (position >= 0) onMove(String(active.id), position);
  };
  return (
    <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={dragEnd}>
      <SortableContext items={columns.map((c) => c.id)} strategy={verticalListSortingStrategy}>
        <ol aria-label="Output columns" className="grid grid-cols-1 gap-1.5">
          {columns.map((column) => (
            <Item
              key={column.id}
              column={column}
              selected={column.id === selected}
              onSelect={() => onSelect(column.id)}
            />
          ))}
        </ol>
      </SortableContext>
    </DndContext>
  );
}
