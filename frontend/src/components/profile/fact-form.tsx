import { zodResolver } from "@hookform/resolvers/zod";
import { useId } from "react";
import { useForm, type FieldValues, type Path } from "react-hook-form";
import { z } from "zod";

import { FormField } from "@/components/forms/form-field";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { NativeSelect } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { ApiError } from "@/lib/api";
import { errorMessage } from "@/lib/errors";
import {
  list,
  PROFICIENCIES,
  SECTION_FIELDS,
  type FactData,
  type FieldSpec,
  type Section,
} from "@/lib/profile";

type FormValues = Record<string, string | boolean>;

const PARTIAL_DATE = /^\d{4}(-(0[1-9]|1[0-2]))?$/;

function schemaFor(fields: FieldSpec[]) {
  const shape: Record<string, z.ZodType> = {};
  for (const field of fields) {
    if (field.kind === "checkbox") {
      shape[field.name] = z.boolean();
    } else if (field.kind === "date") {
      shape[field.name] = z
        .string()
        .trim()
        .refine((v) => v === "" || PARTIAL_DATE.test(v), "Use YYYY or YYYY-MM, e.g. 2021-03");
    } else if (field.required) {
      shape[field.name] = z.string().trim().min(1, `Enter the ${field.label.toLowerCase()}`);
    } else {
      shape[field.name] = z.string();
    }
  }
  return z.object(shape);
}

/** Form values from a fact's data. Lists become one item per line. */
function toValues(fields: FieldSpec[], data: FactData): FormValues {
  const values: FormValues = {};
  for (const field of fields) {
    const value = data[field.name];
    if (field.kind === "checkbox") values[field.name] = value === true;
    else if (field.kind === "list") values[field.name] = list(data, field.name).join("\n");
    else values[field.name] = typeof value === "string" ? value : "";
  }
  return values;
}

/** API data from form values. Empty fields become null, so the server never stores "". */
function toData(fields: FieldSpec[], values: FormValues): FactData {
  const data: FactData = {};
  for (const field of fields) {
    const value = values[field.name];
    if (field.kind === "checkbox") data[field.name] = value === true;
    else if (field.kind === "list")
      data[field.name] = String(value ?? "")
        .split("\n")
        .map((line) => line.trim())
        .filter(Boolean);
    else data[field.name] = String(value ?? "").trim() || null;
  }
  return data;
}

type ServerFieldError = { field: string; message: string };

function serverFieldErrors(error: unknown): ServerFieldError[] {
  if (!(error instanceof ApiError) || !Array.isArray(error.details)) return [];
  return error.details.filter(
    (d): d is ServerFieldError =>
      typeof d === "object" && d !== null && "field" in d && "message" in d,
  );
}

type FactFormProps = {
  section: Section;
  initial?: FactData;
  submitLabel: string;
  onSubmit: (data: FactData) => Promise<unknown>;
  onCancel: () => void;
};

export function FactForm({
  section,
  initial = {},
  submitLabel,
  onSubmit,
  onCancel,
}: FactFormProps) {
  const fields = SECTION_FIELDS[section];
  const formId = useId();
  const form = useForm<FormValues>({
    resolver: zodResolver(schemaFor(fields)) as never,
    defaultValues: toValues(fields, initial),
  });
  const { register, handleSubmit, formState, setError } = form;

  const submit = handleSubmit(async (values) => {
    try {
      await onSubmit(toData(fields, values));
    } catch (error) {
      const fieldErrors = serverFieldErrors(error);
      let placed = false;
      for (const fieldError of fieldErrors) {
        const name = fieldError.field.replace(/^data\.?/, "");
        if (fields.some((f) => f.name === name)) {
          setError(name as Path<FieldValues>, { message: fieldError.message });
          placed = true;
        }
      }
      const message = fieldErrors.find((e) => e.field === "data")?.message;
      if (message || !placed) {
        setError("root", { message: message ?? errorMessage(error) });
      }
    }
  });

  return (
    <form onSubmit={(event) => void submit(event)} className="flex flex-col gap-3" noValidate>
      <div className="grid gap-3 sm:grid-cols-2">
        {fields.map((field) => {
          const error = formState.errors[field.name]?.message;
          const wide = field.kind === "textarea" || field.kind === "list";
          const label = field.required ? `${field.label} (required)` : field.label;
          if (field.kind === "checkbox") {
            return (
              <label key={field.name} className="flex items-center gap-2 text-sm sm:col-span-2">
                <input type="checkbox" className="size-4" {...register(field.name)} />
                {field.label}
              </label>
            );
          }
          if (field.kind === "textarea" || field.kind === "list") {
            const id = `${formId}-${field.name}`;
            return (
              <div key={field.name} className="flex flex-col gap-1.5 sm:col-span-2">
                <Label htmlFor={id}>{label}</Label>
                <Textarea
                  id={id}
                  rows={field.kind === "list" ? 4 : 3}
                  aria-invalid={error ? true : undefined}
                  aria-describedby={field.hint ? `${id}-hint` : undefined}
                  {...register(field.name)}
                />
                {field.hint && (
                  <p id={`${id}-hint`} className="text-xs text-muted-foreground">
                    {field.hint}
                  </p>
                )}
                {error && <p className="text-xs text-destructive">{String(error)}</p>}
              </div>
            );
          }
          if (field.kind === "proficiency") {
            const id = `${formId}-${field.name}`;
            return (
              <div key={field.name} className="flex flex-col gap-1.5">
                <Label htmlFor={id}>{label}</Label>
                <NativeSelect id={id} {...register(field.name)}>
                  <option value="">Not stated</option>
                  {PROFICIENCIES.map((p) => (
                    <option key={p} value={p}>
                      {p[0].toUpperCase() + p.slice(1)}
                    </option>
                  ))}
                </NativeSelect>
              </div>
            );
          }
          return (
            <div key={field.name} className={wide ? "sm:col-span-2" : undefined}>
              <FormField
                label={label}
                hint={field.hint}
                error={error ? String(error) : undefined}
                {...register(field.name)}
              />
            </div>
          );
        })}
      </div>
      {formState.errors.root?.message && (
        <Alert variant="destructive">{formState.errors.root.message}</Alert>
      )}
      <div className="flex gap-2">
        <Button type="submit" disabled={formState.isSubmitting}>
          {formState.isSubmitting ? "Saving…" : submitLabel}
        </Button>
        <Button type="button" variant="outline" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}
