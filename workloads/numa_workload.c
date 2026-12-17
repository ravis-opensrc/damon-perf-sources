#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>

#define MPOL_DEFAULT 0
#define MPOL_BIND 2
#define MPOL_MF_STRICT (1 << 0)
#define MPOL_MF_MOVE (1 << 1)

static volatile sig_atomic_t stop_flag = 0;

static void handle_sig(int sig)
{
	(void)sig;
	stop_flag = 1;
}

static long sys_mbind(void *addr, unsigned long len, int mode,
		      const unsigned long *nodemask, unsigned long maxnode,
		      unsigned flags)
{
	return syscall(SYS_mbind, addr, len, mode, nodemask, maxnode, flags);
}

static long sys_move_pages(int pid, unsigned long count, void **pages,
			   const int *nodes, int *status, int flags)
{
	return syscall(SYS_move_pages, pid, count, pages, nodes, status, flags);
}

static void count_nodes(void *base, size_t n_pages, void **ptrs, int *status,
			long *n0, long *n1, long *other)
{
	size_t i;
	long c0 = 0, c1 = 0, co = 0;

	for (i = 0; i < n_pages; i++)
		ptrs[i] = (char *)base + i * 4096;
	if (sys_move_pages(0, n_pages, ptrs, NULL, status, 0) != 0) {
		perror("move_pages");
		*n0 = *n1 = *other = -1;
		return;
	}
	for (i = 0; i < n_pages; i++) {
		if (status[i] == 0)
			c0++;
		else if (status[i] == 1)
			c1++;
		else
			co++;
	}
	*n0 = c0;
	*n1 = c1;
	*other = co;
}

static void *alloc_tmpfs_on_node1(const char *path, size_t bytes)
{
	int fd = open(path, O_RDWR | O_CREAT | O_TRUNC, 0600);
	unsigned long mask = 1UL << 1; /* node 1 */
	void *p;
	size_t off;

	if (fd < 0) {
		perror(path);
		exit(1);
	}
	if (ftruncate(fd, bytes) != 0) {
		perror("ftruncate");
		exit(1);
	}
	p = mmap(NULL, bytes, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
	close(fd);
	if (p == MAP_FAILED) {
		perror("mmap");
		exit(1);
	}
	if (sys_mbind(p, bytes, MPOL_BIND, &mask, 64,
		      MPOL_MF_STRICT | MPOL_MF_MOVE) != 0) {
		perror("mbind(node1)");
		exit(1);
	}
	for (off = 0; off < bytes; off += 4096)
		((volatile char *)p)[off] = (char)(off >> 12);
	/* Release bind policy so DAMON migrate_hot can move pages to node 0. */
	if (sys_mbind(p, bytes, MPOL_DEFAULT, NULL, 0, 0) != 0) {
		perror("mbind(default)");
		exit(1);
	}
	return p;
}

int main(int argc, char **argv)
{
	size_t mb = argc > 1 ? (size_t)atoi(argv[1]) : 48;
	int duration_s = argc > 2 ? atoi(argv[2]) : 45;
	size_t bytes = mb * 1024UL * 1024UL;
	size_t n_pages = bytes / 4096;
	void *hot, *cold;
	void **ptrs;
	int *status;
	long h0, h1, ho, c0, c1, co;
	struct timespec t0, now;
	long last_sec = -1;
	unsigned long sum = 0;
	unsigned long passes = 0;

	signal(SIGTERM, handle_sig);
	signal(SIGINT, handle_sig);
	setvbuf(stdout, NULL, _IOLBF, 0);

	hot = alloc_tmpfs_on_node1("/tmp/hot.bin", bytes);
	cold = alloc_tmpfs_on_node1("/tmp/cold.bin", bytes);

	ptrs = malloc(n_pages * sizeof(void *));
	status = malloc(n_pages * sizeof(int));
	if (!ptrs || !status) {
		perror("malloc");
		return 1;
	}

	count_nodes(hot, n_pages, ptrs, status, &h0, &h1, &ho);
	count_nodes(cold, n_pages, ptrs, status, &c0, &c1, &co);
	printf("WORKLOAD_READY mb=%zu pages=%zu hot_n0=%ld hot_n1=%ld cold_n0=%ld cold_n1=%ld\n",
	       mb, n_pages, h0, h1, c0, c1);

	clock_gettime(CLOCK_MONOTONIC, &t0);
	while (!stop_flag) {
		size_t off;

		/*
		 * On MAP_SHARED tmpfs, MADV_DONTNEED unmaps PTEs while keeping
		 * the physical folios intact on their current NUMA node.
		 * Touching each page triggers real PERF_COUNT_SW_PAGE_FAULTS_MIN
		 * events with the faulting VA after PTE installation.
		 */
		if (madvise(hot, bytes, MADV_DONTNEED) != 0)
			perror("madvise");
		for (off = 0; off < bytes; off += 4096)
			sum += ((volatile unsigned char *)hot)[off];
		passes++;

		clock_gettime(CLOCK_MONOTONIC, &now);
		long elapsed = now.tv_sec - t0.tv_sec;
		if (elapsed >= last_sec + 2) {
			last_sec = elapsed;
			count_nodes(hot, n_pages, ptrs, status, &h0, &h1, &ho);
			count_nodes(cold, n_pages, ptrs, status, &c0, &c1, &co);
			long hot_near_bp = (h0 + h1) > 0 ? (h0 * 10000L) / (h0 + h1) : 0;
			printf("WORKLOAD_STAT t=%lds passes=%lu hot_n0=%ld hot_n1=%ld hot_near_bp=%ld cold_n0=%ld cold_n1=%ld sum=%lu\n",
			       elapsed, passes, h0, h1, hot_near_bp, c0, c1, sum & 0xff);
		}
		if (elapsed >= duration_s)
			break;
	}

	count_nodes(hot, n_pages, ptrs, status, &h0, &h1, &ho);
	count_nodes(cold, n_pages, ptrs, status, &c0, &c1, &co);
	long hot_near_bp = (h0 + h1) > 0 ? (h0 * 10000L) / (h0 + h1) : 0;
	printf("WORKLOAD_DONE passes=%lu hot_n0=%ld hot_n1=%ld hot_near_bp=%ld cold_n0=%ld cold_n1=%ld\n",
	       passes, h0, h1, hot_near_bp, c0, c1);
	return 0;
}
