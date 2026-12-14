`timescale 1ns/1ps
module registers_tb;
    logic pclk = 0;
    logic presetn = 0;
    logic psel = 0;
    logic penable = 0;
    logic pwrite = 0;
    logic [31:0] paddr = 0;
    logic [31:0] pwdata = 0;
    wire [31:0] prdata;
    wire pready, pslverr;
    int transfers = 0;

    registers dut (.*);
    always #5 pclk = ~pclk;

    // Drive on falling edges, sample on rising edges. Consecutive calls
    // leave PSEL asserted and return to setup without an idle cycle.
    task automatic transfer(input bit write, input logic [31:0] addr,
                            input logic [31:0] data, input bit error);
        @(negedge pclk);
        psel = 1;
        penable = 0;
        pwrite = write;
        paddr = addr;
        pwdata = write ? data : 0;
        @(posedge pclk);
        if (pslverr !== 0) $fatal(1, "Error during setup at %h", addr);
        @(negedge pclk);
        penable = 1;
        @(posedge pclk);
        if (pready !== 1 || pslverr !== error)
            $fatal(1, "Unexpected response at %h write=%b ready=%b error=%b", addr, write, pready, pslverr);
        if (!write && !error && prdata !== data)
            $fatal(1, "Read %h at %h, expected %h", prdata, addr, data);
        transfers++;
    endtask

    task automatic round_trip(input logic [31:0] value);
        transfer(1, 4, value, 0);
        transfer(0, 4, value, 0);
    endtask

    logic [31:0] value;
    initial begin
        if ($test$plusargs("vcd")) begin
            $dumpfile("registers.vcd");
            $dumpvars(0, registers_tb);
        end
        repeat (2) @(posedge pclk);
        @(negedge pclk);
        presetn = 1;
        transfer(0, 0, 32'h4256_4631, 0);
        transfer(0, 8, 32'h0001_0000, 0);
        transfer(0, 4, 0, 0);
        round_trip(32'hffff_ffff);
        round_trip(0);
        round_trip(32'h8000_0000);
        round_trip(1);
        // Reproducible pseudo-random test sequence (xorshift32).
        value = 32'hf1ae_2026;
        repeat (128) begin
            value = value ^ (value << 13);
            value = value ^ (value >> 17);
            value = value ^ (value << 5);
            round_trip(value);
        end
        transfer(1, 0, 0, 1);
        transfer(1, 8, 0, 1);
        transfer(0, 0, 32'h4256_4631, 0);
        transfer(0, 8, 32'h0001_0000, 0);
        for (int offset = 5; offset <= 7; offset++) begin
            transfer(1, offset, 0, 1);
            transfer(0, offset, 0, 1);
        end
        transfer(0, 12, 0, 1);
        transfer(1, 32'hffff_fffc, 0, 1);
        transfer(1, 32'h1004, 0, 1);
        transfer(0, 4, value, 0);
        @(negedge pclk);
        psel = 0;
        pwrite = 1;
        pwdata = 0;
        repeat (2) @(posedge pclk);
        if (pslverr !== 0) $fatal(1, "Deselected peripheral signalled an error");
        transfer(0, 4, value, 0);
        @(negedge pclk);
        psel = 0;
        penable = 0;
        presetn = 0;
        repeat (2) @(posedge pclk);
        @(negedge pclk);
        presetn = 1;
        transfer(0, 4, 0, 0);
        $display("PASS: %0d APB transfers", transfers);
        $finish;
    end
endmodule
