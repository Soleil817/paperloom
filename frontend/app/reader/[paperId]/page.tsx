import ReaderShell from "@/components/ReaderShell";

export default async function ReaderPage({
  params,
  searchParams,
}: {
  params: Promise<{ paperId: string }>;
  searchParams: Promise<{ page?: string }>;
}) {
  const { paperId } = await params;
  const { page } = await searchParams;
  const parsed = Number.parseInt(page ?? "1", 10);
  const initialPage = Number.isFinite(parsed) && parsed > 0 ? parsed : 1;

  return <ReaderShell paperId={paperId} initialPage={initialPage} />;
}
