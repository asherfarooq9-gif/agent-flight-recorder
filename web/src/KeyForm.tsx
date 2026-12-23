import { useState } from "react";

interface Props {
  problem: string | null;
  onKey: (key: string) => void;
}

export function KeyForm({ problem, onKey }: Props) {
  const [key, setKey] = useState("");
  return (
    <main className="signin">
      <form
        onSubmit={(event) => {
          event.preventDefault();
          if (key.trim()) onKey(key.trim());
        }}
      >
        <h1>Flight recorder</h1>
        <p>Every step your agent took, and whether the new version is worse.</p>
        {problem && (
          <p role="alert" className="problem">
            {problem}
          </p>
        )}
        <label htmlFor="read-key">Read key</label>
        <input
          id="read-key"
          name="read-key"
          type="password"
          autoComplete="off"
          required
          aria-describedby="read-key-help"
          value={key}
          onChange={(event) => {
            setKey(event.target.value);
          }}
        />
        <p id="read-key-help" className="help">
          The server’s AFR_READ_KEY. It stays in this browser tab.
        </p>
        <button type="submit" className="button primary">
          Open dashboard
        </button>
      </form>
    </main>
  );
}
