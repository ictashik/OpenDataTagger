import { Field } from "@/components/ui/field";
import { Select } from "@/components/ui/input";
import type { Column } from "./data";

/** Which output column: shared by the gold and arena screens. */
export function ColumnPicker({
  columns,
  value,
  onChange,
}: {
  columns: Column[];
  value: string;
  onChange: (columnId: string) => void;
}) {
  return (
    <div className="w-64 max-w-full">
      <Field label="Column">
        {(control) => (
          <Select {...control} value={value} onChange={(e) => onChange(e.target.value)}>
            {columns.map((column) => (
              <option key={column.id} value={column.id}>
                {column.name}
              </option>
            ))}
          </Select>
        )}
      </Field>
    </div>
  );
}
