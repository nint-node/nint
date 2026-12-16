package settlement

import "testing"

func TestTxGasLimit(t *testing.T) {
	t.Setenv("NINT_GAS_LIMIT", "")
	if TxGasLimit() != DefaultTxGasLimit {
		t.Fatal("sin variable: límite por defecto")
	}
	t.Setenv("NINT_GAS_LIMIT", "25000000")
	if TxGasLimit() != 25_000_000 {
		t.Fatal("NINT_GAS_LIMIT no se aplica")
	}
	for _, malo := range []string{"0", "-5", "mucho"} {
		t.Setenv("NINT_GAS_LIMIT", malo)
		if TxGasLimit() != DefaultTxGasLimit {
			t.Fatalf("valor %q: tiene que volver al de por defecto", malo)
		}
	}
}
