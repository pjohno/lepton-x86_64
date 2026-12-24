// SPDX-License-Identifier: MIT
// Leptronator Go runtime probe: a minimal cgo c-shared library (the shape of a
// gomobile app library). Loading it runs Go runtime initialisation, which on
// Android reads /proc/self/auxv and uses TLS_SLOT_APP; the export runs eight
// goroutines on several threads.
package main

/*
#include <stdint.h>
*/
import "C"

import (
	"fmt"
	"os"
	"runtime"
	"sync"
)

//export LeptronatorGoProbe
func LeptronatorGoProbe() C.int64_t {
	var wg sync.WaitGroup
	sum := make([]int64, 8)
	for i := 0; i < 8; i++ {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			for j := 0; j < 100000; j++ {
				sum[i] += int64(j % (i + 3))
			}
		}(i)
	}
	wg.Wait()
	var total int64
	for _, v := range sum {
		total += v
	}
	fmt.Fprintf(os.Stderr, "LEPTRONATOR_GO goroutines=8 GOMAXPROCS=%d NumCPU=%d total=%d\n", runtime.GOMAXPROCS(0), runtime.NumCPU(), total)
	return C.int64_t(total)
}

func main() {}
