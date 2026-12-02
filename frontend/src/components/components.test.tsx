import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { describeMetric, MetricValue } from "./MetricValue";
import { ErrorState } from "./PageState";
import { STATUSES, StatusBadge, type StatusKey } from "./StatusBadge";

describe("StatusBadge", () => {
  it.each(Object.keys(STATUSES) as StatusKey[])("%s has a text label and an icon", (key) => {
    const { container } = render(<StatusBadge status={key} />);
    expect(screen.getByText(STATUSES[key].label)).toBeInTheDocument();
    expect(container.querySelector("svg[aria-hidden='true']")).not.toBeNull();
  });
});

describe("MetricValue", () => {
  it("distinguishes unknown, no data and a measured zero", () => {
    const texts = [
      describeMetric({ kind: "unknown" }),
      describeMetric({ kind: "no_data" }),
      describeMetric({ kind: "value", value: 0, window: "1h", sampleSize: 3, asOf: "2026-12-02T00:00:00Z" }),
    ];
    expect(new Set(texts).size).toBe(3);
    expect(texts[2]).toBe("0");
  });

  it("shows window, sample size and timestamp for measured values only", () => {
    const { rerender } = render(<MetricValue metric={{ kind: "value", value: 5, window: "1h", sampleSize: 9, asOf: "2026-12-02T00:00:00Z" }} />);
    expect(screen.getByText(/Window 1h, n=9/)).toBeInTheDocument();
    rerender(<MetricValue metric={{ kind: "unknown" }} />);
    expect(screen.queryByText(/Window/)).not.toBeInTheDocument();
  });
});

describe("ErrorState", () => {
  it("shows the request id and no stack or payload", () => {
    render(<ErrorState requestId="req-1" />);
    expect(screen.getByText("req-1")).toBeInTheDocument();
    expect(screen.getByRole("alert")).not.toHaveTextContent(/stack|Error:/i);
  });
});
