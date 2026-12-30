// The saved face's pages, each with when it shows (its page times, the motion rule, Home the rest
// of the time) and which one the Mirror shows now. Times and rules are set under Schedule.
import { Tile } from '../../components/Tile';
import { M, type FaceDoc, type Page } from '../face/editor/model';

interface Props {
  face: FaceDoc | null;
  faceFailed: boolean;
  /** Index of the page showing now, or -1 when that is not known. */
  showing: number;
}

function whenShown(face: FaceDoc, page: Page, index: number): string {
  const { windows, motion } = face.rules;
  const times = windows.filter((window) => window.page === page.id);
  const parts: string[] = [];
  if (times.length) {
    parts.push(M.rangeText(times[0]!) + (times.length > 1 ? ' +' + (times.length - 1) : ''));
  }
  if (motion.page === page.id) parts.push('when someone moves');
  if (!parts.length) parts.push(index === 0 ? 'the rest of the time' : 'not scheduled');
  return parts.join(' · ');
}

export function PagesTile({ face, faceFailed, showing }: Props) {
  return (
    <Tile title="pages" titleId="tile-pages" className="mirror-pages">
      {face ? (
        <ul className="mirror-page-list">
          {face.pages.map((page, index) => (
            <li key={page.id} data-now={index === showing ? 'true' : undefined}>
              <b>{page.name}</b>
              {index === showing ? <em className="mirror-now-chip">now</em> : null}
              <span>{whenShown(face, page, index)}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="hint" role="status">
          {faceFailed ? 'Pages could not be loaded.' : 'Loading pages…'}
        </p>
      )}
    </Tile>
  );
}
