import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { ClinicalSearchResponse } from "@/features/search/schemas";

import { SearchOutcome } from "./search-results";

const baseResponse: ClinicalSearchResponse = {
  query: "recurring headaches with visual aura",
  results: [
    {
      patient: { id: "patient-0001", displayName: "Jordan Lee" },
      bestMatch: {
        documentId: "document-000001",
        documentType: "specialist_note",
        documentTitle: "Neurology consult",
        documentDate: "2026-01-01",
        snippet: "Reports recurrent headaches preceded by flashing lights.",
        relevanceScore: 0.87,
      },
      additionalMatchingDocuments: 1,
    },
  ],
  meta: { resultCount: 1, tookMs: 12 },
};

describe("SearchOutcome", () => {
  it("renders each result with the patient, match, and evidence", () => {
    render(
      <SearchOutcome
        query="recurring headaches with visual aura"
        practiceName="Northside Family Medicine"
        response={baseResponse}
        errorMessage={null}
        isValidationError={false}
      />,
    );

    expect(screen.getByRole("link", { name: "Jordan Lee" })).toHaveAttribute(
      "href",
      "/patients/patient-0001",
    );
    expect(screen.getByText("Neurology consult")).toBeInTheDocument();
    expect(screen.getByText(/preceded by flashing lights/)).toBeInTheDocument();
    expect(screen.getByText("87% match")).toBeInTheDocument();
    expect(screen.getByText(/1 more matching document/)).toBeInTheDocument();
  });

  it("shows an empty state when nothing matched", () => {
    render(
      <SearchOutcome
        query="an unrelated presentation"
        practiceName="Northside Family Medicine"
        response={{ ...baseResponse, results: [] }}
        errorMessage={null}
        isValidationError={false}
      />,
    );

    expect(screen.getByText("No matching records")).toBeInTheDocument();
    expect(screen.getByText(/an unrelated presentation/)).toBeInTheDocument();
  });

  it("distinguishes an invalid query from a backend failure", () => {
    render(
      <SearchOutcome
        query=""
        practiceName="Northside Family Medicine"
        response={null}
        errorMessage="query must not be blank"
        isValidationError={true}
      />,
    );

    expect(screen.getByText("Check your search")).toBeInTheDocument();
    expect(screen.getByText("query must not be blank")).toBeInTheDocument();
  });
});
