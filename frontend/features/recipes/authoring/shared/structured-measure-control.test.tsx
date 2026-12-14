import { fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import type { CatalogUnit } from "../../shared/measurement-unit-model";
import {
  createBlankExactMeasureDraft,
  type StructuredMeasureDraft,
} from "./structured-measure";
import { IngredientAmountControl } from "./ingredient-amount-control";
import {
  DurationMeasureControl,
  TemperatureMeasureControl,
} from "./structured-measure-control";

const units: CatalogUnit[] = [
  {
    id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
    key: "gram",
    dimension: "mass",
    canonical_label: "gram",
    plural_label: "grams",
    symbol: "g",
    display_style: "symbol",
    aliases: ["grams"],
    active: true,
    provenance: "Test fixture",
  },
  {
    id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
    key: "minute",
    dimension: "time",
    canonical_label: "minute",
    plural_label: "minutes",
    symbol: "min",
    display_style: "word",
    aliases: ["minutes"],
    active: true,
    provenance: "Test fixture",
  },
  {
    id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
    key: "celsius",
    dimension: "temperature",
    canonical_label: "degree Celsius",
    plural_label: "degrees Celsius",
    symbol: "°C",
    display_style: "symbol",
    aliases: ["Celsius"],
    active: true,
    provenance: "Test fixture",
  },
  {
    id: "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
    key: "can",
    dimension: "package",
    canonical_label: "can",
    plural_label: "cans",
    symbol: null,
    display_style: "word",
    aliases: ["cans"],
    active: true,
    provenance: "Test fixture",
  },
];

function Harness({
  initial = createBlankExactMeasureDraft(),
  catalogUnits = units,
}: {
  initial?: StructuredMeasureDraft;
  catalogUnits?: CatalogUnit[];
}) {
  const [value, setValue] = useState(initial);
  return (
    <IngredientAmountControl
      idPrefix="ingredient-one-measure"
      label="Amount"
      contextLabel="Ingredient 1: Sugar"
      value={value}
      units={catalogUnits}
      onChange={setValue}
    />
  );
}

function openIngredientAmountEditor() {
  fireEvent.click(
    screen.getByRole("button", { name: /^Edit amount/i }),
  );
  return screen.getByRole("dialog");
}

describe("structured measure controls", () => {
  it("starts with familiar amount and unit fields and retains every raw branch", () => {
    render(<Harness />);
    const group = screen.getByRole("group", { name: "Amount for Ingredient 1: Sugar" });
    expect(within(group).getByRole("button", { name: /^Edit amount/i })).toBeVisible();
    const editor = openIngredientAmountEditor();
    expect(within(editor).getByRole("textbox", { name: "Amount" })).toHaveValue("");
    expect(within(editor).getByRole("combobox", { name: "Unit" })).toHaveValue("");
    expect(
      within(within(editor).getByRole("combobox", { name: "Unit" })).queryByRole(
        "option",
        { name: /can/i },
      ),
    ).toBeNull();

    fireEvent.change(within(editor).getByRole("textbox", { name: "Amount" }), {
      target: { value: "1.2500" },
    });
    fireEvent.change(within(editor).getByRole("combobox", { name: "Unit" }), {
      target: { value: units[0].id },
    });

    fireEvent.click(within(editor).getByRole("button", { name: "More amount options" }));
    expect(within(editor).getByRole("radio", { name: "Exact" })).toBeChecked();
    expect(
      within(within(editor).getByRole("combobox", { name: "Unit" })).getByRole(
        "option",
        { name: /can/i },
      ),
    ).toBeVisible();
    fireEvent.click(within(editor).getByRole("radio", { name: "Range" }));
    fireEvent.change(within(editor).getByRole("textbox", { name: "Minimum amount" }), {
      target: { value: "1" },
    });
    fireEvent.change(within(editor).getByRole("textbox", { name: "Maximum amount" }), {
      target: { value: "2" },
    });
    fireEvent.click(within(editor).getByRole("radio", { name: "To taste" }));
    expect(within(editor).queryByRole("combobox", { name: "Unit" })).toBeNull();

    fireEvent.click(within(editor).getByRole("radio", { name: "Exact" }));
    expect(within(editor).getByRole("textbox", { name: "Amount" })).toHaveValue("1.2500");
    expect(within(editor).getByRole("combobox", { name: "Unit" })).toHaveValue(units[0].id);
    fireEvent.click(within(editor).getByRole("radio", { name: "Range" }));
    expect(within(editor).getByRole("textbox", { name: "Minimum amount" })).toHaveValue("1");
    expect(within(editor).getByRole("textbox", { name: "Maximum amount" })).toHaveValue("2");
  });

  it("reveals saved advanced values with a plain-language summary without exposing IDs", () => {
    const packageSizeId = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee";
    const { rerender } = render(
      <IngredientAmountControl
        idPrefix="advanced-measure"
        label="Amount"
        value={{
          mode: "range",
          exactValue: "",
          rangeMinimum: "1",
          rangeMaximum: "2.5",
          unit: units[0],
          packageSizeId: null,
        }}
        units={units}
        onChange={() => undefined}
      />,
    );

    expect(screen.getByRole("button", { name: "Edit amount, 1–2.5 g" })).toHaveTextContent("1–2.5 g");
    const editor = openIngredientAmountEditor();
    expect(within(editor).getByRole("textbox", { name: "Minimum amount" })).toHaveValue("1");

    rerender(
      <IngredientAmountControl
        idPrefix="advanced-measure"
        label="Amount"
        value={{
          mode: "exact",
          exactValue: "2",
          rangeMinimum: "",
          rangeMaximum: "",
          unit: units[3],
          packageSizeId,
        }}
        units={units}
        onChange={() => undefined}
      />,
    );

    expect(within(editor).getByText(/package details preserved/i)).toBeVisible();
    expect(within(editor).getByText(/stay attached unless you change the unit/i)).toBeVisible();
    expect(screen.queryByText(packageSizeId)).toBeNull();
  });

  it("shows an unavailable historical unit but prevents choosing it again", () => {
    const unavailable = { ...units[0], active: false };
    render(
      <Harness
        catalogUnits={units.filter((unit) => unit.id !== unavailable.id)}
        initial={{
          mode: "exact",
          exactValue: "2",
          rangeMinimum: "",
          rangeMaximum: "",
          unit: unavailable,
          packageSizeId: null,
        }}
      />,
    );
    const editor = openIngredientAmountEditor();
    const unit = within(editor).getByRole("combobox", { name: "Unit" });
    expect(unit).toHaveValue(unavailable.id);
    expect(within(unit).getByRole("option", { name: /gram.*unavailable/i })).toBeDisabled();
  });

  it("connects leaf errors to invalid native fields", () => {
    render(
      <IngredientAmountControl
        idPrefix="errored-measure"
        label="Amount"
        value={{
          mode: "range",
          exactValue: "",
          rangeMinimum: "2",
          rangeMaximum: "1",
          unit: null,
          packageSizeId: null,
        }}
        units={units}
        errors={{ maximum: "Maximum must follow minimum.", unit: "Choose a unit." }}
        onChange={() => undefined}
      />,
    );
    const trigger = screen.getByRole("button", { name: /^Edit amount, / });
    expect(trigger).toHaveAttribute("data-invalid", "true");
    expect(trigger).toHaveAccessibleDescription(
      "Maximum must follow minimum.",
    );
    expect(
      document.getElementById(
        trigger.getAttribute("aria-describedby") as string,
      ),
    ).toHaveClass("visually-hidden");
    const editor = openIngredientAmountEditor();
    const maximum = within(editor).getByRole("textbox", {
      name: "Maximum amount",
    });
    expect(maximum).toHaveAttribute(
      "aria-invalid",
      "true",
    );
    expect(
      document.getElementById(
        maximum.getAttribute("aria-describedby") as string,
      ),
    ).toHaveClass("visually-hidden");
    expect(within(editor).getByRole("combobox", { name: "Unit" })).toHaveAccessibleDescription(
      "Choose a unit.",
    );
  });

  it("filters units and qualitative choices for duration and temperature wrappers", () => {
    const value: StructuredMeasureDraft = {
      mode: "exact",
      exactValue: "5",
      rangeMinimum: "",
      rangeMaximum: "",
      unit: null,
      packageSizeId: null,
    };
    render(
      <>
        <DurationMeasureControl
          idPrefix="duration"
          label="Duration"
          value={value}
          units={units}
          onChange={() => undefined}
        />
        <TemperatureMeasureControl
          idPrefix="temperature"
          label="Temperature"
          value={value}
          units={units}
          onChange={() => undefined}
        />
      </>,
    );
    const duration = screen.getByRole("group", { name: "Duration" });
    expect(within(duration).getByRole("option", { name: /minute/i })).toBeInTheDocument();
    expect(within(duration).queryByRole("option", { name: /gram/i })).toBeNull();
    expect(within(duration).queryByRole("radio", { name: "To taste" })).toBeNull();
    const temperature = screen.getByRole("group", { name: "Temperature" });
    expect(within(temperature).getByRole("option", { name: /celsius/i })).toBeInTheDocument();
    expect(within(temperature).queryByRole("option", { name: /minute/i })).toBeNull();
  });

  it("clears ingredient-specific package metadata when the unit changes", () => {
    const onChange = vi.fn();
    render(
      <IngredientAmountControl
        idPrefix="packaged-measure"
        label="Amount"
        value={{
          mode: "exact",
          exactValue: "2",
          rangeMinimum: "",
          rangeMaximum: "",
          unit: units[3],
          packageSizeId: "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
        }}
        units={units}
        onChange={onChange}
      />,
    );

    const editor = openIngredientAmountEditor();
    fireEvent.change(within(editor).getByRole("combobox", { name: "Unit" }), {
      target: { value: "" },
    });

    expect(onChange).toHaveBeenCalledWith({
      mode: "exact",
      exactValue: "2",
      rangeMinimum: "",
      rangeMaximum: "",
      unit: null,
      packageSizeId: null,
    });
  });
});
