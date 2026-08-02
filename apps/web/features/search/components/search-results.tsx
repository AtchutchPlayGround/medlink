import Link from "next/link";

import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Card, CardBody } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { DOCUMENT_TYPE_LABELS } from "@/features/clinical-documents/document-types";
import type { ClinicalSearchResponse } from "@/features/search/schemas";
import { formatDocumentDate } from "@/lib/format";

interface SearchOutcomeProps {
  query: string;
  practiceName: string;
  response: ClinicalSearchResponse | null;
  errorMessage: string | null;
  isValidationError: boolean;
}

export function SearchOutcome({
  query,
  practiceName,
  response,
  errorMessage,
  isValidationError,
}: SearchOutcomeProps) {
  if (errorMessage) {
    return (
      <Alert
        tone={isValidationError ? "warning" : "danger"}
        title={isValidationError ? "Check your search" : "Search is unavailable"}
      >
        {errorMessage}
      </Alert>
    );
  }

  if (!response) return null;

  if (response.results.length === 0) {
    return (
      <EmptyState
        title="No matching records"
        description={`No documents in ${practiceName} appear related to "${query}".`}
      />
    );
  }

  return <SearchResultList results={response.results} />;
}

function SearchResultList({ results }: { results: ClinicalSearchResponse["results"] }) {
  return (
    <ul className="space-y-4">
      {results.map((result) => (
        <li key={result.patient.id}>
          <Card>
            <CardBody className="space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <Link
                  href={`/patients/${result.patient.id}`}
                  className="text-lg font-semibold text-primary hover:underline"
                >
                  {result.patient.displayName}
                </Link>
                <Badge tone="info">
                  {Math.round(result.bestMatch.relevanceScore * 100)}% match
                </Badge>
              </div>

              <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-sm">
                <span className="font-medium text-content">
                  {result.bestMatch.documentTitle}
                </span>
                <Badge>{DOCUMENT_TYPE_LABELS[result.bestMatch.documentType]}</Badge>
                <span className="text-content-muted">
                  {formatDocumentDate(result.bestMatch.documentDate)}
                </span>
              </div>

              <p className="text-sm text-content-secondary">{result.bestMatch.snippet}</p>

              {result.additionalMatchingDocuments > 0 ? (
                <p className="text-xs text-content-muted">
                  +{result.additionalMatchingDocuments} more matching document
                  {result.additionalMatchingDocuments === 1 ? "" : "s"} for this patient
                </p>
              ) : null}
            </CardBody>
          </Card>
        </li>
      ))}
    </ul>
  );
}
