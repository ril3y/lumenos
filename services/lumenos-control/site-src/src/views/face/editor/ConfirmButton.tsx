// A two-step button: the first press arms it (red, "Confirm …") for 5 s; the second runs it.
import { useEditorActions, useFaceEditor } from './useFaceEditor';

interface Props {
  id: string;
  label: string;
  sure: string;
  onConfirm: () => void;
}

export function ConfirmButton({ id, label, sure, onConfirm }: Props) {
  const { armed, saving } = useFaceEditor();
  const { arm } = useEditorActions();
  const isArmed = armed === id;
  return (
    <button
      type="button"
      className={isArmed ? 'danger' : 'secondary'}
      data-confirm={id}
      disabled={saving}
      onClick={(event) => {
        if (saving) return;
        if (!isArmed) {
          event.currentTarget.focus();
          arm(id);
          return;
        }
        arm(null);
        onConfirm();
      }}
    >
      {isArmed ? sure : label}
    </button>
  );
}
