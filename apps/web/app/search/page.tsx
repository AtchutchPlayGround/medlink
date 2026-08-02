import { Button } from "@/components/ui/button";
import { Card, CardBody } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { SelectField, TextField } from "@/components/ui/input";
import {
  DOCUMENT_TYPES,
  DOCUMENT_TYPE_LABELS,
  type DocumentType,
} from "@/features/clinical-documents/document-types";
import { searchClinicalRecords } from "@/features/search/api";
import { SearchOutcome } from "@/features/search/components/search-results";
import type { ClinicalSearchResponse } from "@/features/search/schemas";
import { fetchSession } from "@/features/session/api";
import { ApiError } from "@/lib/api/client";

export const metadata = { title: "Clinical search" };

interface PageProps {
  searchParams: Promise<{ q?: string; documentType?: string }>;
}

function asDocumentType(value: string | undefined): DocumentType | undefined {
  return DOCUMENT_TYPES.includes(value as DocumentType) ? (value as DocumentType) : undefined;
}

export default async function ClinicalSearchPage({ searchParams }: PageProps) {
  const { q, documentType: rawDocumentType } = await searchParams;
  const session = await fetchSession();

  const hasSubmitted = q !== undefined;
  const query = q ?? "";
  const documentType = asDocumentType(rawDocumentType);

  let response: ClinicalSearchResponse | null = null;
  let errorMessage: string | null = null;
  let isValidationError = false;

  if (hasSubmitted) {
    try {
      response = await searchClinicalRecords({
        query,
        documentTypes: documentType ? [documentType] : undefined,
      });
    } catch (error) {
      if (error instanceof ApiError) {
        isValidationError = error.status === 422;
        errorMessage = error.message;
      } else {
        errorMessage = "Something went wrong while searching. Please try again.";
      }
    }
  }

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">Clinical search</h1>
        <p className="mt-1 text-content-secondary">
          Describe a presentation in plain language to find patients in{" "}
          {session.practiceName} whose existing documents are relevant.
        </p>
      </header>

      <Card>
        <CardBody>
          <form className="flex flex-wrap items-end gap-4" action="/search">
            <div className="min-w-64 flex-1">
              <TextField
                label="Presentation"
                name="q"
                defaultValue={query}
                placeholder="recurring headaches preceded by flashing lights, nausea..."
                maxLength={500}
              />
            </div>
            <div className="w-56">
              <SelectField
                label="Document type"
                name="documentType"
                defaultValue={documentType ?? ""}
              >
                <option value="">All document types</option>
                {DOCUMENT_TYPES.map((type) => (
                  <option key={type} value={type}>
                    {DOCUMENT_TYPE_LABELS[type]}
                  </option>
                ))}
              </SelectField>
            </div>
            <Button type="submit">Search</Button>
          </form>
          <p className="mt-3 text-xs text-content-muted">
            Retrieval only — results reflect similarity to existing notes, not a diagnosis.
          </p>
        </CardBody>
      </Card>

      {!hasSubmitted ? (
        <EmptyState
          title="Describe a presentation to get started"
          description="Search matches existing clinical notes and reports by meaning, not just keywords."
        />
      ) : (
        <SearchOutcome
          query={query}
          practiceName={session.practiceName}
          response={response}
          errorMessage={errorMessage}
          isValidationError={isValidationError}
        />
      )}
    </div>
  );
}
