import { Link } from "react-router";
import { NotFoundState } from "../components/PageState";

export default function NotFoundPage() {
  return (
    <>
      <h1 className="mb-4 text-2xl font-semibold">Not found</h1>
      <NotFoundState
        backLabel="Back to Overview"
        backTo={
          <Link to="/" className="underline">
            Back to Overview
          </Link>
        }
      />
    </>
  );
}
