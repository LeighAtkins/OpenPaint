import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';

interface Candidate {
  original: string;
  sha256: string;
  household: string;
  sourceKeys: string[];
  approvedBy: string;
  ordinaryRolledFrontVisible: boolean;
  priorDevelopmentExposure: 'clear';
  exposureReview: Record<string, { manifestSha256: string; evidenceFile: string }>;
}
interface BankItem { groupId?: string; projectKey?: string; id?: string }
const sha = (bytes: Buffer) => createHash('sha256').update(bytes).digest('hex');
const key = (value: string) => value.trim().toLowerCase();

function check(file: string, bankRoot: string) {
  const intake = JSON.parse(readFileSync(file, 'utf8'));
  if (intake.guide !== 'rolled-front' || intake.label !== 'C2' ||
      !Array.isArray(intake.slots) || intake.slots.length !== 5) {
    throw Error('Expected the five-slot rolled-front C2 intake template.');
  }
  const entries: Candidate[] = intake.slots.filter((slot: unknown) => slot !== null);
  if (entries.length < 3) throw Error(`Waiting for independent fronts (${entries.length}/3 minimum).`);
  const banks = ['v2_pipeline/unified_manifest.json', 'v3_pipeline/v3_manifest.json'].map(name => {
    const bytes = readFileSync(join(bankRoot, name));
    const items: BankItem[] = JSON.parse(bytes.toString('utf8')).items;
    if (!items?.length) throw Error('Empty training manifest: ' + name);
    const keys = items.flatMap(row => [row.groupId, row.projectKey, row.id])
      .filter((k): k is string => typeof k === 'string').map(key);
    return { name, hash: sha(bytes), keys: new Set(keys) };
  });
  const households = new Set<string>(), photos = new Set<string>(), sources = new Set<string>();
  for (const [index, entry] of entries.entries()) {
    const fail = (message: string): never => { throw Error(`Front ${index + 1}: ${message}`); };
    if (!entry.original || !entry.household?.trim() || !entry.approvedBy?.trim() ||
        entry.ordinaryRolledFrontVisible !== true || entry.priorDevelopmentExposure !== 'clear') {
      fail('Original, household, reviewer, visibility or development review missing.');
    }
    const bytes = readFileSync(resolve(dirname(file), entry.original));
    if (!bytes.length || sha(bytes) !== entry.sha256) fail('Original photo hash mismatch.');
    if (photos.has(entry.sha256) || households.has(key(entry.household))) fail('Duplicate photo or household.');
    photos.add(entry.sha256);
    households.add(key(entry.household));
    if (!Array.isArray(entry.sourceKeys) || !entry.sourceKeys.length ||
        !entry.sourceKeys.every(k => typeof k === 'string' && k.trim())) fail('Supply the source project or order keys.');
    const aliases = entry.sourceKeys.map(key);
    if (aliases.some(k => sources.has(k))) fail('Source also belongs to another slot.');
    aliases.forEach(k => sources.add(k));
    for (const bank of banks) {
      if ([key(entry.household), ...aliases].some(k => bank.keys.has(k))) fail('Known household/source in ' + bank.name);
      const review = entry.exposureReview?.[bank.name];
      if (review?.manifestSha256 !== bank.hash || !review.evidenceFile) fail('Missing or stale review for ' + bank.name);
      if (!readFileSync(resolve(dirname(file), review.evidenceFile), 'utf8').trim()) fail('Empty exposure evidence.');
    }
  }
  console.log(`${entries.length} independently approved household records checked against both manifest revisions.`);
}

try {
  const [file, bankRoot] = process.argv.slice(2);
  if (!file || !bankRoot) throw Error('Usage: node scripts/check-rolled-c2-intake.ts INTAKE.json LINE_PIPELINE_DIRECTORY');
  check(resolve(file), resolve(bankRoot));
} catch (error) {
  console.error(error instanceof Error ? error.message : String(error));
  process.exitCode = 1;
}
